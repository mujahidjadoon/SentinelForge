"""Persistence for Phase 8 controlled orchestration."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import cast

from pydantic import ValidationError

from sentinelforge.exceptions import (
    AgentProfileNotFoundError,
    AgentProfilePersistenceError,
    OrchestrationPersistenceError,
    OrchestrationRunNotFoundError,
    WorkflowNotFoundError,
    WorkflowPersistenceError,
)
from sentinelforge.models.enums import (
    AgentMessageType,
    AgentMessageVisibility,
    AgentProfileStatus,
    AgentTaskStatus,
    OrchestrationFailureCategory,
    OrchestrationOutcome,
    OrchestrationRunStatus,
    TaskFailurePolicy,
    WorkflowStatus,
)
from sentinelforge.models.json import JsonObject, json_dumps_canonical
from sentinelforge.orchestrations.identifiers import (
    workflow_edge_record_id,
    workflow_task_record_id,
)
from sentinelforge.orchestrations.models import (
    AgentMessage,
    AgentProfile,
    AgentTaskAttempt,
    OrchestratedAgentTask,
    OrchestrationEvent,
    OrchestrationRequest,
    OrchestrationRun,
    WorkflowDefinition,
    WorkflowResult,
)


class AgentProfileRepository:
    """Persist and retrieve versioned orchestration agent profiles."""

    def upsert_profile_definition(
        self,
        connection: sqlite3.Connection,
        profile: AgentProfile,
        *,
        source_path: str,
    ) -> None:
        """Insert or update a local profile definition snapshot."""
        try:
            existing = connection.execute(
                """
                SELECT content_hash FROM agent_profiles
                WHERE agent_profile_id = ? AND version = ?
                LIMIT 1
                """,
                (profile.agent_profile_id, profile.version),
            ).fetchone()
            if (
                existing is not None
                and str(existing["content_hash"])
                and str(existing["content_hash"]) != (profile.content_hash or "")
            ):
                msg = (
                    "Agent profile content drift for existing version: "
                    f"{profile.agent_profile_id}@{profile.version}"
                )
                raise AgentProfilePersistenceError(msg)
            connection.execute(
                """
                INSERT INTO agent_profiles (
                    agent_profile_id, name, version, role, description, status,
                    definition_json, content_hash, source_path, created_at, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_profile_id, version) DO UPDATE SET
                    name = excluded.name,
                    role = excluded.role,
                    description = excluded.description,
                    status = excluded.status,
                    definition_json = excluded.definition_json,
                    content_hash = excluded.content_hash,
                    source_path = excluded.source_path,
                    metadata_json = excluded.metadata_json
                """,
                (
                    profile.agent_profile_id,
                    profile.name,
                    profile.version,
                    profile.role.value,
                    profile.description,
                    profile.status.value,
                    json_dumps_canonical(profile.model_dump(mode="json")),
                    profile.content_hash or "",
                    source_path,
                    _datetime_text_required(profile.created_at),
                    json_dumps_canonical(profile.metadata),
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not persist agent profile: {profile.agent_profile_id}"
            raise AgentProfilePersistenceError(msg) from exc

    def get_profile(
        self,
        connection: sqlite3.Connection,
        profile_id: str,
        version: str | None = None,
    ) -> AgentProfile:
        """Return one profile by ID and optional version."""
        row = self._get_profile_row(connection, profile_id, version)
        return _profile_from_row(row)

    def get_active_profile(self, connection: sqlite3.Connection, profile_id: str) -> AgentProfile:
        """Return the active version for one profile ID."""
        try:
            row = connection.execute(
                """
                SELECT definition_json FROM agent_profiles
                WHERE agent_profile_id = ? AND status = ?
                ORDER BY version DESC
                LIMIT 1
                """,
                (profile_id, AgentProfileStatus.ACTIVE.value),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read agent profile: {profile_id}"
            raise AgentProfilePersistenceError(msg) from exc
        if row is None:
            msg = f"Agent profile not found: {profile_id}"
            raise AgentProfileNotFoundError(msg)
        return _profile_from_row(cast(sqlite3.Row, row))

    def list_profiles(self, connection: sqlite3.Connection, *, limit: int) -> list[sqlite3.Row]:
        """Return profile metadata rows in deterministic order."""
        try:
            return list(
                connection.execute(
                    """
                    SELECT agent_profile_id, name, version, role, status, content_hash,
                           source_path, created_at
                    FROM agent_profiles
                    ORDER BY agent_profile_id, version
                    LIMIT ?
                    """,
                    (max(1, limit),),
                ).fetchall()
            )
        except sqlite3.Error as exc:
            msg = "Could not list agent profiles"
            raise AgentProfilePersistenceError(msg) from exc

    def verify_profile_hash(
        self,
        connection: sqlite3.Connection,
        profile_id: str,
        version: str | None = None,
    ) -> bool:
        """Return whether the stored profile definition validates against its content hash."""
        profile = self.get_profile(connection, profile_id, version)
        return bool(profile.content_hash)

    def _get_profile_row(
        self,
        connection: sqlite3.Connection,
        profile_id: str,
        version: str | None,
    ) -> sqlite3.Row:
        where = "agent_profile_id = ?"
        params: tuple[object, ...] = (profile_id,)
        if version is not None:
            where = "agent_profile_id = ? AND version = ?"
            params = (profile_id, version)
        try:
            row = connection.execute(
                f"""
                SELECT definition_json FROM agent_profiles
                WHERE {where}
                ORDER BY version DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read agent profile: {profile_id}"
            raise AgentProfilePersistenceError(msg) from exc
        if row is None:
            msg = f"Agent profile not found: {profile_id}"
            raise AgentProfileNotFoundError(msg)
        return cast(sqlite3.Row, row)


class WorkflowRepository:
    """Persist and retrieve versioned orchestration workflows."""

    def upsert_workflow_definition(
        self,
        connection: sqlite3.Connection,
        workflow: WorkflowDefinition,
        *,
        source_path: str,
    ) -> None:
        """Insert or update a workflow definition and declared graph."""
        try:
            existing = connection.execute(
                """
                SELECT content_hash FROM workflow_definitions
                WHERE workflow_id = ? AND version = ?
                LIMIT 1
                """,
                (workflow.workflow_id, workflow.version),
            ).fetchone()
            if (
                existing is not None
                and str(existing["content_hash"])
                and str(existing["content_hash"]) != (workflow.content_hash or "")
            ):
                msg = (
                    "Workflow content drift for existing version: "
                    f"{workflow.workflow_id}@{workflow.version}"
                )
                raise WorkflowPersistenceError(msg)
            connection.execute(
                """
                INSERT INTO workflow_definitions (
                    workflow_id, name, version, description, status, entry_task_id,
                    definition_json, content_hash, source_path, created_at, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workflow_id, version) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    status = excluded.status,
                    entry_task_id = excluded.entry_task_id,
                    definition_json = excluded.definition_json,
                    content_hash = excluded.content_hash,
                    source_path = excluded.source_path,
                    metadata_json = excluded.metadata_json
                """,
                (
                    workflow.workflow_id,
                    workflow.name,
                    workflow.version,
                    workflow.description,
                    workflow.status.value,
                    workflow.entry_task_id,
                    json_dumps_canonical(workflow.model_dump(mode="json")),
                    workflow.content_hash or "",
                    source_path,
                    _datetime_text_required(workflow.created_at),
                    json_dumps_canonical(workflow.metadata),
                ),
            )
            for index, task in enumerate(workflow.tasks):
                connection.execute(
                    """
                    INSERT INTO workflow_tasks (
                        workflow_task_record_id, workflow_id, workflow_version, task_id,
                        name, agent_profile_id, required, instructions,
                        output_contract_json, allowed_tool_names_json, maximum_attempts,
                        maximum_tool_calls, failure_policy, task_order, metadata_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(workflow_task_record_id) DO UPDATE SET
                        name = excluded.name,
                        agent_profile_id = excluded.agent_profile_id,
                        required = excluded.required,
                        instructions = excluded.instructions,
                        output_contract_json = excluded.output_contract_json,
                        allowed_tool_names_json = excluded.allowed_tool_names_json,
                        maximum_attempts = excluded.maximum_attempts,
                        maximum_tool_calls = excluded.maximum_tool_calls,
                        failure_policy = excluded.failure_policy,
                        task_order = excluded.task_order,
                        metadata_json = excluded.metadata_json
                    """,
                    (
                        workflow_task_record_id(
                            workflow.workflow_id,
                            workflow.version,
                            task.task_id,
                        ),
                        workflow.workflow_id,
                        workflow.version,
                        task.task_id,
                        task.name,
                        task.agent_profile_id,
                        1 if task.required else 0,
                        task.instructions,
                        json_dumps_canonical(task.output_contract),
                        json_dumps_canonical({"items": task.allowed_tool_names}),
                        task.maximum_attempts,
                        task.maximum_tool_calls,
                        task.failure_policy.value,
                        index,
                        json_dumps_canonical(task.metadata),
                    ),
                )
            for edge in workflow.edges:
                connection.execute(
                    """
                    INSERT INTO workflow_edges (
                        workflow_edge_record_id, workflow_id, workflow_version, edge_id,
                        source_task_id, target_task_id, edge_type,
                        required_output_keys_json, metadata_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(workflow_edge_record_id) DO UPDATE SET
                        source_task_id = excluded.source_task_id,
                        target_task_id = excluded.target_task_id,
                        edge_type = excluded.edge_type,
                        required_output_keys_json = excluded.required_output_keys_json,
                        metadata_json = excluded.metadata_json
                    """,
                    (
                        workflow_edge_record_id(
                            workflow.workflow_id,
                            workflow.version,
                            edge.edge_id,
                        ),
                        workflow.workflow_id,
                        workflow.version,
                        edge.edge_id,
                        edge.source_task_id,
                        edge.target_task_id,
                        edge.edge_type.value,
                        json_dumps_canonical({"items": edge.required_output_keys}),
                        json_dumps_canonical(edge.metadata),
                    ),
                )
        except sqlite3.Error as exc:
            msg = f"Could not persist workflow: {workflow.workflow_id}"
            raise WorkflowPersistenceError(msg) from exc

    def get_workflow(
        self,
        connection: sqlite3.Connection,
        workflow_id: str,
        version: str | None = None,
    ) -> WorkflowDefinition:
        """Return one workflow by ID and optional version."""
        row = self._get_workflow_row(connection, workflow_id, version)
        return _workflow_from_row(row)

    def get_active_workflow(
        self,
        connection: sqlite3.Connection,
        workflow_id: str,
    ) -> WorkflowDefinition:
        """Return the active workflow version for one ID."""
        try:
            row = connection.execute(
                """
                SELECT definition_json FROM workflow_definitions
                WHERE workflow_id = ? AND status = ?
                ORDER BY version DESC
                LIMIT 1
                """,
                (workflow_id, WorkflowStatus.ACTIVE.value),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read workflow: {workflow_id}"
            raise WorkflowPersistenceError(msg) from exc
        if row is None:
            msg = f"Workflow not found: {workflow_id}"
            raise WorkflowNotFoundError(msg)
        return _workflow_from_row(cast(sqlite3.Row, row))

    def list_workflows(self, connection: sqlite3.Connection, *, limit: int) -> list[sqlite3.Row]:
        """Return workflow metadata rows."""
        try:
            return list(
                connection.execute(
                    """
                    SELECT workflow_id, name, version, status, entry_task_id,
                           content_hash, source_path, created_at
                    FROM workflow_definitions
                    ORDER BY workflow_id, version
                    LIMIT ?
                    """,
                    (max(1, limit),),
                ).fetchall()
            )
        except sqlite3.Error as exc:
            msg = "Could not list workflows"
            raise WorkflowPersistenceError(msg) from exc

    def list_workflow_tasks(
        self,
        connection: sqlite3.Connection,
        *,
        workflow_id: str,
        version: str,
    ) -> list[sqlite3.Row]:
        """Return persisted workflow task rows."""
        return list(
            connection.execute(
                """
                SELECT * FROM workflow_tasks
                WHERE workflow_id = ? AND workflow_version = ?
                ORDER BY task_order, task_id
                """,
                (workflow_id, version),
            ).fetchall()
        )

    def list_workflow_edges(
        self,
        connection: sqlite3.Connection,
        *,
        workflow_id: str,
        version: str,
    ) -> list[sqlite3.Row]:
        """Return persisted workflow edge rows."""
        return list(
            connection.execute(
                """
                SELECT * FROM workflow_edges
                WHERE workflow_id = ? AND workflow_version = ?
                ORDER BY edge_id
                """,
                (workflow_id, version),
            ).fetchall()
        )

    def verify_workflow_hash(
        self,
        connection: sqlite3.Connection,
        workflow_id: str,
        version: str | None = None,
    ) -> bool:
        """Return whether a workflow has a stored content hash."""
        workflow = self.get_workflow(connection, workflow_id, version)
        return bool(workflow.content_hash)

    def _get_workflow_row(
        self,
        connection: sqlite3.Connection,
        workflow_id: str,
        version: str | None,
    ) -> sqlite3.Row:
        where = "workflow_id = ?"
        params: tuple[object, ...] = (workflow_id,)
        if version is not None:
            where = "workflow_id = ? AND version = ?"
            params = (workflow_id, version)
        try:
            row = connection.execute(
                f"""
                SELECT definition_json FROM workflow_definitions
                WHERE {where}
                ORDER BY version DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read workflow: {workflow_id}"
            raise WorkflowPersistenceError(msg) from exc
        if row is None:
            msg = f"Workflow not found: {workflow_id}"
            raise WorkflowNotFoundError(msg)
        return cast(sqlite3.Row, row)


class OrchestrationRepository:
    """Persist orchestration runs, tasks, attempts, messages, events, and results."""

    def create_run(self, connection: sqlite3.Connection, run: OrchestrationRun) -> None:
        """Insert one orchestration run."""
        try:
            connection.execute(
                """
                INSERT INTO orchestration_runs (
                    orchestration_run_id, workflow_id, workflow_version, workflow_hash,
                    request_json, request_hash, status, outcome, current_task_id,
                    total_tasks, completed_tasks, failed_tasks, blocked_tasks, skipped_tasks,
                    total_tool_calls, total_attempts, total_messages, started_at,
                    completed_at, duration_ms, created_by, content_hash, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _run_values(run),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create orchestration run: {run.orchestration_run_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def update_run(self, connection: sqlite3.Connection, run: OrchestrationRun) -> None:
        """Update aggregate fields for a non-terminal orchestration run."""
        try:
            connection.execute(
                """
                UPDATE orchestration_runs
                SET status = ?, outcome = ?, current_task_id = ?, completed_tasks = ?,
                    failed_tasks = ?, blocked_tasks = ?, skipped_tasks = ?,
                    total_tool_calls = ?, total_attempts = ?, total_messages = ?,
                    started_at = ?, completed_at = ?, duration_ms = ?,
                    content_hash = ?, metadata_json = ?
                WHERE orchestration_run_id = ?
                """,
                (
                    run.status.value,
                    None if run.outcome is None else run.outcome.value,
                    run.current_task_id,
                    run.completed_tasks,
                    run.failed_tasks,
                    run.blocked_tasks,
                    run.skipped_tasks,
                    run.total_tool_calls,
                    run.total_attempts,
                    run.total_messages,
                    _datetime_text(run.started_at),
                    _datetime_text(run.completed_at),
                    run.duration_ms,
                    run.content_hash,
                    json_dumps_canonical(run.metadata),
                    run.orchestration_run_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update orchestration run: {run.orchestration_run_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def get_run(self, connection: sqlite3.Connection, run_id: str) -> OrchestrationRun:
        """Return one orchestration run."""
        try:
            row = connection.execute(
                """
                SELECT * FROM orchestration_runs
                WHERE orchestration_run_id = ?
                LIMIT 1
                """,
                (run_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            msg = f"Could not read orchestration run: {run_id}"
            raise OrchestrationPersistenceError(msg) from exc
        if row is None:
            msg = f"Orchestration run not found: {run_id}"
            raise OrchestrationRunNotFoundError(msg)
        return _run_from_row(cast(sqlite3.Row, row))

    def list_runs(self, connection: sqlite3.Connection, *, limit: int) -> list[OrchestrationRun]:
        """Return recent orchestration runs."""
        try:
            rows = connection.execute(
                """
                SELECT * FROM orchestration_runs
                ORDER BY COALESCE(started_at, completed_at) DESC, orchestration_run_id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        except sqlite3.Error as exc:
            msg = "Could not list orchestration runs"
            raise OrchestrationPersistenceError(msg) from exc
        return [_run_from_row(row) for row in rows]

    def create_tasks(
        self,
        connection: sqlite3.Connection,
        tasks: list[OrchestratedAgentTask],
    ) -> None:
        """Insert deterministic workflow tasks for a run."""
        try:
            connection.executemany(
                """
                INSERT INTO orchestration_agent_tasks (
                    agent_task_id, orchestration_run_id, workflow_task_id,
                    agent_profile_id, agent_profile_version, agent_profile_hash,
                    status, attempt_number, input_context_hash, output_hash,
                    failure_policy, waiting_approval_request_id, started_at,
                    completed_at, duration_ms, error_code, error_message, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_task_values(task) for task in tasks],
            )
        except sqlite3.Error as exc:
            msg = "Could not create orchestration agent tasks"
            raise OrchestrationPersistenceError(msg) from exc

    def update_task(self, connection: sqlite3.Connection, task: OrchestratedAgentTask) -> None:
        """Update one non-terminal orchestration agent task."""
        try:
            connection.execute(
                """
                UPDATE orchestration_agent_tasks
                SET status = ?, attempt_number = ?, input_context_hash = ?,
                    output_hash = ?, waiting_approval_request_id = ?, started_at = ?,
                    completed_at = ?, duration_ms = ?, error_code = ?,
                    error_message = ?, metadata_json = ?
                WHERE agent_task_id = ?
                """,
                (
                    task.status.value,
                    task.attempt_number,
                    task.input_context_hash,
                    task.output_hash,
                    task.waiting_approval_request_id,
                    _datetime_text(task.started_at),
                    _datetime_text(task.completed_at),
                    task.duration_ms,
                    task.error_code,
                    task.error_message,
                    json_dumps_canonical(task.metadata),
                    task.agent_task_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update orchestration agent task: {task.agent_task_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def get_task(self, connection: sqlite3.Connection, agent_task_id: str) -> OrchestratedAgentTask:
        """Return one orchestration agent task."""
        row = connection.execute(
            "SELECT * FROM orchestration_agent_tasks WHERE agent_task_id = ? LIMIT 1",
            (agent_task_id,),
        ).fetchone()
        if row is None:
            msg = f"Orchestration agent task not found: {agent_task_id}"
            raise OrchestrationRunNotFoundError(msg)
        return _task_from_row(cast(sqlite3.Row, row))

    def list_tasks(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> list[OrchestratedAgentTask]:
        """Return tasks for an orchestration run."""
        rows = connection.execute(
            """
            SELECT * FROM orchestration_agent_tasks
            WHERE orchestration_run_id = ?
            ORDER BY workflow_task_id
            """,
            (run_id,),
        ).fetchall()
        return [_task_from_row(row) for row in rows]

    def create_attempt(self, connection: sqlite3.Connection, attempt: AgentTaskAttempt) -> None:
        """Insert one task attempt."""
        try:
            connection.execute(
                """
                INSERT INTO agent_task_attempts (
                    attempt_id, agent_task_id, attempt_number, status, input_hash,
                    output_hash, tool_call_count, message_count, started_at,
                    completed_at, duration_ms, failure_category, error_code,
                    error_message, result_fingerprint
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _attempt_values(attempt),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create agent task attempt: {attempt.attempt_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def update_attempt(self, connection: sqlite3.Connection, attempt: AgentTaskAttempt) -> None:
        """Finalize one task attempt."""
        try:
            connection.execute(
                """
                UPDATE agent_task_attempts
                SET status = ?, output_hash = ?, tool_call_count = ?, message_count = ?,
                    completed_at = ?, duration_ms = ?, failure_category = ?,
                    error_code = ?, error_message = ?, result_fingerprint = ?
                WHERE attempt_id = ?
                """,
                (
                    attempt.status.value,
                    attempt.output_hash,
                    attempt.tool_call_count,
                    attempt.message_count,
                    _datetime_text(attempt.completed_at),
                    attempt.duration_ms,
                    None if attempt.failure_category is None else attempt.failure_category.value,
                    attempt.error_code,
                    attempt.error_message,
                    attempt.result_fingerprint,
                    attempt.attempt_id,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not update agent task attempt: {attempt.attempt_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def list_attempts(
        self,
        connection: sqlite3.Connection,
        agent_task_id: str,
    ) -> list[AgentTaskAttempt]:
        """Return attempts for one task."""
        rows = connection.execute(
            """
            SELECT * FROM agent_task_attempts
            WHERE agent_task_id = ?
            ORDER BY attempt_number
            """,
            (agent_task_id,),
        ).fetchall()
        return [_attempt_from_row(row) for row in rows]

    def create_message(self, connection: sqlite3.Connection, message: AgentMessage) -> None:
        """Insert one immutable structured message."""
        try:
            connection.execute(
                """
                INSERT INTO agent_messages (
                    agent_message_id, orchestration_run_id, source_task_id, target_task_id,
                    message_type, visibility, subject, content, evidence_references_json,
                    sequence_number, created_at, content_hash, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _message_values(message),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create agent message: {message.agent_message_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def list_messages(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> list[AgentMessage]:
        """Return messages for one orchestration run."""
        rows = connection.execute(
            """
            SELECT * FROM agent_messages
            WHERE orchestration_run_id = ?
            ORDER BY sequence_number
            """,
            (run_id,),
        ).fetchall()
        return [_message_from_row(row) for row in rows]

    def record_event(self, connection: sqlite3.Connection, event: OrchestrationEvent) -> None:
        """Insert one orchestration event."""
        try:
            connection.execute(
                """
                INSERT INTO orchestration_events (
                    orchestration_event_id, orchestration_run_id, agent_task_id,
                    event_type, sequence_number, details_json, created_at, content_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.orchestration_event_id,
                    event.orchestration_run_id,
                    event.agent_task_id,
                    event.event_type,
                    event.sequence_number,
                    json_dumps_canonical(event.details),
                    _datetime_text_required(event.created_at),
                    event.content_hash,
                ),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create orchestration event: {event.orchestration_event_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def list_events(
        self,
        connection: sqlite3.Connection,
        run_id: str,
    ) -> list[OrchestrationEvent]:
        """Return orchestration events for one run."""
        rows = connection.execute(
            """
            SELECT * FROM orchestration_events
            WHERE orchestration_run_id = ?
            ORDER BY sequence_number
            """,
            (run_id,),
        ).fetchall()
        return [_event_from_row(row) for row in rows]

    def create_result(self, connection: sqlite3.Connection, result: WorkflowResult) -> None:
        """Insert one final workflow result."""
        try:
            connection.execute(
                """
                INSERT INTO orchestration_results (
                    orchestration_result_id, orchestration_run_id, outcome, summary,
                    task_results_json, evidence_references_json, failed_tasks_json,
                    blocked_tasks_json, warnings_json, limitations_json,
                    result_fingerprint, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _result_values(result),
            )
        except sqlite3.Error as exc:
            msg = f"Could not create orchestration result: {result.orchestration_run_id}"
            raise OrchestrationPersistenceError(msg) from exc

    def get_result(self, connection: sqlite3.Connection, run_id: str) -> WorkflowResult:
        """Return one final workflow result."""
        row = connection.execute(
            "SELECT * FROM orchestration_results WHERE orchestration_run_id = ? LIMIT 1",
            (run_id,),
        ).fetchone()
        if row is None:
            msg = f"Orchestration result not found: {run_id}"
            raise OrchestrationRunNotFoundError(msg)
        return _result_from_row(cast(sqlite3.Row, row))


def _profile_from_row(row: sqlite3.Row) -> AgentProfile:
    try:
        return AgentProfile.model_validate(json.loads(row["definition_json"]))
    except (json.JSONDecodeError, TypeError, ValidationError) as exc:
        msg = "Persisted agent profile failed validation"
        raise AgentProfilePersistenceError(msg) from exc


def _workflow_from_row(row: sqlite3.Row) -> WorkflowDefinition:
    try:
        return WorkflowDefinition.model_validate(json.loads(row["definition_json"]))
    except (json.JSONDecodeError, TypeError, ValidationError) as exc:
        msg = "Persisted workflow failed validation"
        raise WorkflowPersistenceError(msg) from exc


def _run_values(run: OrchestrationRun) -> tuple[object, ...]:
    return (
        run.orchestration_run_id,
        run.workflow_id,
        run.workflow_version,
        run.workflow_hash,
        json_dumps_canonical(run.request.model_dump(mode="json")),
        run.request_hash,
        run.status.value,
        None if run.outcome is None else run.outcome.value,
        run.current_task_id,
        run.total_tasks,
        run.completed_tasks,
        run.failed_tasks,
        run.blocked_tasks,
        run.skipped_tasks,
        run.total_tool_calls,
        run.total_attempts,
        run.total_messages,
        _datetime_text(run.started_at),
        _datetime_text(run.completed_at),
        run.duration_ms,
        run.created_by,
        run.content_hash,
        json_dumps_canonical(run.metadata),
    )


def _run_from_row(row: sqlite3.Row) -> OrchestrationRun:
    try:
        return OrchestrationRun(
            orchestration_run_id=row["orchestration_run_id"],
            workflow_id=row["workflow_id"],
            workflow_version=row["workflow_version"],
            workflow_hash=row["workflow_hash"],
            request=OrchestrationRequest.model_validate(json.loads(row["request_json"])),
            request_hash=row["request_hash"],
            status=OrchestrationRunStatus(row["status"]),
            outcome=None if row["outcome"] is None else OrchestrationOutcome(row["outcome"]),
            current_task_id=row["current_task_id"],
            total_tasks=row["total_tasks"],
            completed_tasks=row["completed_tasks"],
            failed_tasks=row["failed_tasks"],
            blocked_tasks=row["blocked_tasks"],
            skipped_tasks=row["skipped_tasks"],
            total_tool_calls=row["total_tool_calls"],
            total_attempts=row["total_attempts"],
            total_messages=row["total_messages"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            duration_ms=row["duration_ms"],
            created_by=row["created_by"],
            content_hash=row["content_hash"],
            metadata=_json_object(row["metadata_json"]),
        )
    except (json.JSONDecodeError, TypeError, ValidationError, ValueError) as exc:
        msg = "Persisted orchestration run failed validation"
        raise OrchestrationPersistenceError(msg) from exc


def _task_values(task: OrchestratedAgentTask) -> tuple[object, ...]:
    return (
        task.agent_task_id,
        task.orchestration_run_id,
        task.workflow_task_id,
        task.agent_profile_id,
        task.agent_profile_version,
        task.agent_profile_hash,
        task.status.value,
        task.attempt_number,
        task.input_context_hash,
        task.output_hash,
        task.failure_policy.value,
        task.waiting_approval_request_id,
        _datetime_text(task.started_at),
        _datetime_text(task.completed_at),
        task.duration_ms,
        task.error_code,
        task.error_message,
        json_dumps_canonical(task.metadata),
    )


def _task_from_row(row: sqlite3.Row) -> OrchestratedAgentTask:
    return OrchestratedAgentTask(
        agent_task_id=row["agent_task_id"],
        orchestration_run_id=row["orchestration_run_id"],
        workflow_task_id=row["workflow_task_id"],
        agent_profile_id=row["agent_profile_id"],
        agent_profile_version=row["agent_profile_version"],
        agent_profile_hash=row["agent_profile_hash"],
        status=AgentTaskStatus(row["status"]),
        attempt_number=row["attempt_number"],
        input_context_hash=row["input_context_hash"],
        output_hash=row["output_hash"],
        failure_policy=TaskFailurePolicy(row["failure_policy"]),
        waiting_approval_request_id=row["waiting_approval_request_id"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        duration_ms=row["duration_ms"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        metadata=_json_object(row["metadata_json"]),
    )


def _attempt_values(attempt: AgentTaskAttempt) -> tuple[object, ...]:
    return (
        attempt.attempt_id,
        attempt.agent_task_id,
        attempt.attempt_number,
        attempt.status.value,
        attempt.input_hash,
        attempt.output_hash,
        attempt.tool_call_count,
        attempt.message_count,
        _datetime_text_required(attempt.started_at),
        _datetime_text(attempt.completed_at),
        attempt.duration_ms,
        None if attempt.failure_category is None else attempt.failure_category.value,
        attempt.error_code,
        attempt.error_message,
        attempt.result_fingerprint,
    )


def _attempt_from_row(row: sqlite3.Row) -> AgentTaskAttempt:
    return AgentTaskAttempt(
        attempt_id=row["attempt_id"],
        agent_task_id=row["agent_task_id"],
        attempt_number=row["attempt_number"],
        status=AgentTaskStatus(row["status"]),
        input_hash=row["input_hash"],
        output_hash=row["output_hash"],
        tool_call_count=row["tool_call_count"],
        message_count=row["message_count"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        duration_ms=row["duration_ms"],
        failure_category=(
            None
            if row["failure_category"] is None
            else OrchestrationFailureCategory(row["failure_category"])
        ),
        error_code=row["error_code"],
        error_message=row["error_message"],
        result_fingerprint=row["result_fingerprint"],
    )


def _message_values(message: AgentMessage) -> tuple[object, ...]:
    return (
        message.agent_message_id,
        message.orchestration_run_id,
        message.source_task_id,
        message.target_task_id,
        message.message_type.value,
        message.visibility.value,
        message.subject,
        message.content,
        json_dumps_canonical({"items": message.evidence_references}),
        message.sequence_number,
        _datetime_text_required(message.created_at),
        message.content_hash,
        json_dumps_canonical(message.metadata),
    )


def _message_from_row(row: sqlite3.Row) -> AgentMessage:
    return AgentMessage(
        agent_message_id=row["agent_message_id"],
        orchestration_run_id=row["orchestration_run_id"],
        source_task_id=row["source_task_id"],
        target_task_id=row["target_task_id"],
        message_type=AgentMessageType(row["message_type"]),
        visibility=AgentMessageVisibility(row["visibility"]),
        subject=row["subject"],
        content=row["content"],
        evidence_references=_json_items(row["evidence_references_json"]),
        sequence_number=row["sequence_number"],
        created_at=row["created_at"],
        content_hash=row["content_hash"],
        metadata=_json_object(row["metadata_json"]),
    )


def _event_from_row(row: sqlite3.Row) -> OrchestrationEvent:
    return OrchestrationEvent(
        orchestration_event_id=row["orchestration_event_id"],
        orchestration_run_id=row["orchestration_run_id"],
        agent_task_id=row["agent_task_id"],
        event_type=row["event_type"],
        sequence_number=row["sequence_number"],
        details=_json_object(row["details_json"]),
        created_at=row["created_at"],
        content_hash=row["content_hash"],
    )


def _result_values(result: WorkflowResult) -> tuple[object, ...]:
    return (
        result.orchestration_result_id,
        result.orchestration_run_id,
        result.outcome.value,
        result.summary,
        json_dumps_canonical({"items": result.task_results}),
        json_dumps_canonical({"items": result.evidence_references}),
        json_dumps_canonical({"items": result.failed_tasks}),
        json_dumps_canonical({"items": result.blocked_tasks}),
        json_dumps_canonical({"items": result.warnings}),
        json_dumps_canonical({"items": result.limitations}),
        result.result_fingerprint,
        _datetime_text_required(result.created_at),
    )


def _result_from_row(row: sqlite3.Row) -> WorkflowResult:
    return WorkflowResult(
        orchestration_result_id=row["orchestration_result_id"],
        orchestration_run_id=row["orchestration_run_id"],
        outcome=OrchestrationOutcome(row["outcome"]),
        summary=row["summary"],
        task_results=cast(list[JsonObject], _json_item_values(row["task_results_json"])),
        evidence_references=_json_items(row["evidence_references_json"]),
        failed_tasks=_json_items(row["failed_tasks_json"]),
        blocked_tasks=_json_items(row["blocked_tasks_json"]),
        warnings=_json_items(row["warnings_json"]),
        limitations=_json_items(row["limitations_json"]),
        result_fingerprint=row["result_fingerprint"],
        created_at=row["created_at"],
    )


def _datetime_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _datetime_text_required(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _json_object(value: str | None) -> JsonObject:
    if value is None:
        return {}
    decoded = json.loads(value)
    if isinstance(decoded, dict):
        return cast(JsonObject, decoded)
    return {}


def _json_items(value: str | None) -> list[str]:
    if value is None:
        return []
    decoded = json.loads(value)
    if isinstance(decoded, dict):
        raw = decoded.get("items", [])
        if isinstance(raw, list):
            return [str(item) for item in raw]
    return []


def _json_item_values(value: str | None) -> list[object]:
    if value is None:
        return []
    decoded = json.loads(value)
    if isinstance(decoded, dict):
        raw = decoded.get("items", [])
        if isinstance(raw, list):
            return raw
    return []
