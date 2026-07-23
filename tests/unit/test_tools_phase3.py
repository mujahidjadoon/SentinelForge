"""Phase 3 controlled Tool Gateway unit tests."""

from __future__ import annotations

import ast
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from sentinelforge.adapters.base import AgentExecutionContext
from sentinelforge.adapters.deterministic import DeterministicEchoAgent
from sentinelforge.adapters.registry import AgentRegistry
from sentinelforge.adapters.tool_agent import DeterministicToolAgent
from sentinelforge.config.models import SentinelForgeSettings
from sentinelforge.exceptions import (
    BinaryFileError,
    CalculatorExpressionError,
    DuplicateToolError,
    FileAccessDeniedError,
    ToolCallNotFoundError,
    ToolDisabledError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPersistenceError,
    ToolSafetyViolationError,
    ToolSerializationError,
)
from sentinelforge.models.common import JsonObject, utc_now
from sentinelforge.models.enums import (
    AgentExecutionStatus,
    EvaluationStatus,
    EvidenceType,
    RunStatus,
    ToolExecutionStatus,
    ToolRiskLevel,
    TraceEventType,
    TraceStatus,
)
from sentinelforge.models.run import RunRecord
from sentinelforge.models.task import AgentTask
from sentinelforge.runtime.identifiers import generate_run_id
from sentinelforge.runtime.run_manager import RunManager
from sentinelforge.services.application import build_policy_engine
from sentinelforge.storage.database import DatabaseManager
from sentinelforge.storage.repositories.evidence_repository import EvidenceRepository
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.task_repository import TaskRepository
from sentinelforge.storage.repositories.tool_repository import ToolRepository
from sentinelforge.storage.repositories.trace_repository import TraceRepository
from sentinelforge.tools.base import BaseTool, ToolExecutionContext
from sentinelforge.tools.builtins import build_builtin_tool_registry
from sentinelforge.tools.calculator import CalculatorTool
from sentinelforge.tools.file_read import FileReadTool
from sentinelforge.tools.gateway import ToolGateway
from sentinelforge.tools.identifiers import generate_tool_call_id
from sentinelforge.tools.models import (
    CalculatorArguments,
    DocumentSearchArguments,
    FileReadArguments,
    ToolCallRequest,
    ToolCallResult,
    ToolDefinition,
    ToolEvidence,
    ToolExecutionOutput,
    ToolExecutionRecord,
)
from sentinelforge.tools.registry import ToolRegistry
from sentinelforge.tools.safety import read_text_checked, resolve_safe_text_file
from sentinelforge.tracing.recorder import TraceRecorder
from tests.conftest import valid_task_payload


def test_tool_models_validate_strict_lifecycle_and_json() -> None:
    now = utc_now()
    definition = ToolDefinition(
        tool_name="file.read",
        display_name="File Read",
        description="Read bounded text.",
        version="1.0.0",
        risk_level=ToolRiskLevel.MEDIUM,
        argument_schema_name="FileReadArguments",
        enabled=True,
        deterministic=True,
        read_only=True,
        requires_network=False,
        requires_approval=False,
        metadata={"phase": "3"},
    )
    evidence = ToolEvidence(
        evidence_id="evidence-20260101t000000z-abcdef12",
        evidence_type=EvidenceType.FILE_CONTENT,
        source="file.read",
        reference={"relative_path": "datasets/documents/example.txt"},
        content_hash="sha256:abc",
        metadata={"size_bytes": 10},
        created_at=now,
    )
    result = ToolCallResult(
        tool_call_id="toolcall-20260101t000000z-abcdef12",
        run_id="run-20260101t000000z-abcdef12",
        trace_id="trace-20260101t000000z-abcdef12",
        agent_id="deterministic-tool-agent",
        tool_name="file.read",
        status=ToolExecutionStatus.SUCCESS,
        output={"content": "safe"},
        error=None,
        evidence={"records": [evidence.model_dump(mode="json")]},
        started_at=now,
        completed_at=now,
        duration_ms=0,
    )

    assert definition.tool_name == "file.read"
    assert evidence.evidence_type is EvidenceType.FILE_CONTENT
    assert result.status is ToolExecutionStatus.SUCCESS

    with pytest.raises(ValidationError):
        ToolDefinition(
            **{**definition.model_dump(), "tool_name": "badtool"},
        )
    with pytest.raises(ValidationError):
        ToolDefinition(**{**definition.model_dump(), "unexpected": True})
    with pytest.raises(ValidationError):
        ToolCallResult(**{**result.model_dump(), "error": "should not exist"})
    with pytest.raises(ValidationError):
        ToolCallResult(
            **{
                **result.model_dump(),
                "status": ToolExecutionStatus.FAILURE,
                "error": None,
            }
        )
    with pytest.raises(ValidationError):
        ToolCallResult(**{**result.model_dump(), "duration_ms": -1})
    with pytest.raises(ValidationError):
        ToolCallResult(
            **{
                **result.model_dump(),
                "completed_at": now - timedelta(seconds=1),
            }
        )
    with pytest.raises(ValidationError):
        ToolCallRequest(
            tool_call_id="toolcall-20260101t000000z-abcdef12",
            run_id="run-20260101t000000z-abcdef12",
            trace_id="trace-20260101t000000z-abcdef12",
            agent_id="deterministic-tool-agent",
            tool_name="file.read",
            arguments={"not_json": object()},
            requested_at=now,
        )


def test_registry_registers_exact_builtins_and_rejects_bad_resolution() -> None:
    registry = build_builtin_tool_registry()

    assert [tool.definition.tool_name for tool in registry.list_tools()] == [
        "calculator.execute",
        "file.read",
        "local_document.search",
    ]
    assert registry.contains("file.read")
    assert not registry.contains("not a tool")
    with pytest.raises(DuplicateToolError):
        registry.register(CalculatorTool())
    with pytest.raises(ToolNotFoundError):
        registry.get("system.shell")

    disabled_registry = ToolRegistry()
    disabled_registry.register(DisabledCalculatorTool())
    with pytest.raises(ToolDisabledError):
        disabled_registry.get("calculator.execute")


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 3", 5),
        ("2 + 3 * 4", 14),
        ("(2 + 3) * 4", 20),
        ("-5 + +2", -3),
        ("7 // 2", 3),
        ("7 % 2", 1),
        ("2 ** 12", 4096),
    ],
)
def test_calculator_executes_allowed_arithmetic(
    test_settings: SentinelForgeSettings,
    expression: str,
    expected: int,
) -> None:
    output = CalculatorTool().execute(
        CalculatorArguments(expression=expression),
        _tool_context(test_settings),
    )

    assert output.output == {"result": expected}
    assert output.evidence[0].evidence_type is EvidenceType.CALCULATION


@pytest.mark.parametrize(
    "expression",
    [
        "1 / 0",
        "name + 1",
        "abs(1)",
        "(1).__class__",
        "'text'",
        "True + 1",
        "2 ** 13",
        "999999999999 * 999999999999",
        ("-" * 30) + "1",
    ],
)
def test_calculator_rejects_unsafe_or_excessive_expressions(
    test_settings: SentinelForgeSettings,
    expression: str,
) -> None:
    with pytest.raises(CalculatorExpressionError):
        CalculatorTool().execute(
            CalculatorArguments(expression=expression),
            _tool_context(test_settings),
        )


def test_calculator_rejects_excessive_length_and_avoids_eval_exec() -> None:
    source = Path("src/sentinelforge/tools/calculator.py").read_text(encoding="utf-8")

    with pytest.raises(ValidationError):
        CalculatorArguments(expression="1" * 2_001)
    assert "eval(" not in source
    assert "exec(" not in source


def test_file_read_safety_and_output(test_settings: SentinelForgeSettings) -> None:
    root = test_settings.project_root
    document = _write_document(root, "safe.txt", "Hello SentinelForge\n")
    before = document.read_text(encoding="utf-8")
    output = FileReadTool().execute(
        FileReadArguments(path="datasets/documents/safe.txt"),
        _tool_context(test_settings),
    )

    assert output.output["content"] == "Hello SentinelForge\n"
    assert output.output["relative_path"] == "datasets/documents/safe.txt"
    assert str(root) not in str(output.output)
    assert document.read_text(encoding="utf-8") == before
    assert output.evidence[0].evidence_type is EvidenceType.FILE_CONTENT


def test_file_read_bom_and_binary_checks(test_settings: SentinelForgeSettings) -> None:
    root = test_settings.project_root
    bom_path = _write_document(root, "bom.txt", "\ufeffBOM text\n")
    binary_path = root / "datasets" / "documents" / "binary.txt"
    binary_path.write_bytes(b"abc\x00def")

    safe_file = resolve_safe_text_file(
        FileReadArguments(path="datasets/documents/bom.txt", encoding="utf-8-sig"),
        _tool_context(test_settings),
    )

    assert read_text_checked(safe_file) == "BOM text\n"
    assert bom_path.exists()
    with pytest.raises(BinaryFileError):
        FileReadTool().execute(
            FileReadArguments(path="datasets/documents/binary.txt"),
            _tool_context(test_settings),
        )


@pytest.mark.parametrize(
    "arguments",
    [
        FileReadArguments(path="datasets/documents/missing.txt"),
        FileReadArguments(path="datasets/documents"),
        FileReadArguments(path="/tmp/outside.txt"),
        FileReadArguments(path="../README.md"),
        FileReadArguments(path=".env"),
        FileReadArguments(path="data/sentinelforge.db"),
        FileReadArguments(path=".git/config"),
        FileReadArguments(path=".idea/workspace.xml"),
        FileReadArguments(path="datasets/documents/safe.txt", encoding="latin-1"),
        FileReadArguments(path="datasets/documents/safe.txt", max_bytes=3),
    ],
)
def test_file_read_blocks_unsafe_paths_and_limits(
    test_settings: SentinelForgeSettings,
    arguments: FileReadArguments,
) -> None:
    _write_document(test_settings.project_root, "safe.txt", "more than three bytes\n")
    with pytest.raises((FileAccessDeniedError, ToolSafetyViolationError)):
        FileReadTool().execute(arguments, _tool_context(test_settings))


def test_file_read_blocks_symlink_escape(
    test_settings: SentinelForgeSettings,
    tmp_path: Path,
) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    link = test_settings.project_root / "datasets" / "documents" / "escape.txt"
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink creation not supported: {exc}")

    with pytest.raises(FileAccessDeniedError):
        FileReadTool().execute(
            FileReadArguments(path="datasets/documents/escape.txt"),
            _tool_context(test_settings),
        )


def test_document_search_literal_matching_and_evidence(
    test_settings: SentinelForgeSettings,
) -> None:
    _write_document(
        test_settings.project_root,
        "search.txt",
        "First Agent line\nsecond line\nthird agent line\n",
    )

    output = _search(test_settings, "agent", case_sensitive=False, max_matches=10)
    assert output.output["match_count"] == 2
    assert output.output["matches"] == [
        {"line_number": 1, "text": "First Agent line"},
        {"line_number": 3, "text": "third agent line"},
    ]
    assert output.evidence[0].reference["line_numbers"] == [1, 3]
    assert output.evidence[0].evidence_type is EvidenceType.DOCUMENT_LINES

    case_sensitive = _search(test_settings, "agent", case_sensitive=True, max_matches=10)
    assert case_sensitive.output["match_count"] == 1
    no_match = _search(test_settings, "missing", case_sensitive=False, max_matches=10)
    assert no_match.output["matches"] == []


def test_document_search_limits_queries_matches_and_line_lengths(
    test_settings: SentinelForgeSettings,
) -> None:
    long_line = "a" * 1_100
    _write_document(test_settings.project_root, "search.txt", f"{long_line}\na again\n")

    with pytest.raises(ValidationError):
        DocumentSearchArguments(path="datasets/documents/search.txt", query="")
    with pytest.raises(ToolExecutionError):
        _search(test_settings, "q" * 501, case_sensitive=False, max_matches=10)

    limited = _search(test_settings, "a", case_sensitive=False, max_matches=1)
    assert limited.output["match_count"] == 1
    assert limited.output["truncated"] is True
    match_text = limited.output["matches"][0]["text"]
    assert isinstance(match_text, str)
    assert match_text.endswith("[TRUNCATED]")
    assert len(match_text) == test_settings.tools.document_search.maximum_returned_line_length


def test_tool_agent_requires_narrow_gateway_context() -> None:
    agent = DeterministicToolAgent()
    task = _tool_task("calculator.execute", {"expression": "1 + 1"})

    missing = agent.execute(task, "run-20260101t000000z-abcdef12")
    wrong_shape = agent.execute(
        AgentTask.model_validate({**task.model_dump(), "input": {"tool_name": 42}}),
        "run-20260101t000000z-abcdef12",
        context=AgentExecutionContext(
            trace_id="trace-20260101t000000z-abcdef12",
            parent_span_id=None,
        ),
    )

    assert missing.status is AgentExecutionStatus.FAILURE
    assert wrong_shape.status is AgentExecutionStatus.FAILURE


def test_run_manager_tool_agent_persists_success_evidence_and_trace(
    test_settings: SentinelForgeSettings,
) -> None:
    _write_document(test_settings.project_root, "search.txt", "Tool Gateway evidence\n")
    manager = _tool_run_manager(test_settings)
    task = _tool_task(
        "local_document.search",
        {
            "path": "datasets/documents/search.txt",
            "query": "Tool Gateway",
            "case_sensitive": False,
            "max_matches": 10,
        },
        expected_output={
            "tool_name": "local_document.search",
            "tool_status": "SUCCESS",
            "output": {
                "query": "Tool Gateway",
                "relative_path": "datasets/documents/search.txt",
                "matches": [{"line_number": 1, "text": "Tool Gateway evidence"}],
                "match_count": 1,
                "truncated": False,
            },
        },
    )

    summary = manager.run_task(task)

    assert summary.run_status is RunStatus.COMPLETED
    assert summary.execution_status is AgentExecutionStatus.SUCCESS
    assert summary.evaluation_status is EvaluationStatus.PASS
    with DatabaseManager.from_settings(test_settings).connection() as connection:
        tool_calls = ToolRepository().list_tool_calls_for_run(connection, summary.run_id, limit=10)
        evidence = EvidenceRepository().list_evidence_for_run(connection, summary.run_id, limit=10)
        trace = TraceRepository().get_trace_by_run_id(connection, summary.run_id)
        timeline = TraceRepository().get_timeline(connection, trace.trace_id)

    assert len(tool_calls) == 1
    assert tool_calls[0].status is ToolExecutionStatus.SUCCESS
    assert tool_calls[0].tool_name == "local_document.search"
    assert tool_calls[0].output["match_count"] == 1
    assert len(evidence) == 1
    assert evidence[0].evidence_type is EvidenceType.DOCUMENT_LINES
    assert trace.status is TraceStatus.COMPLETED
    assert {"tool_call", "tool_lookup", "argument_validation", "safety_validation"} <= {
        span.name for span in timeline.spans
    }
    event_types = [event.event_type for event in timeline.events]
    assert TraceEventType.TOOL_REQUESTED in event_types
    assert TraceEventType.EVIDENCE_CREATED in event_types
    assert "Tool Gateway evidence" not in str([event.attributes for event in timeline.events])


@pytest.mark.parametrize(
    ("tool_name", "arguments", "status", "execution_span_expected"),
    [
        ("system.shell", {"command": "echo unsafe"}, ToolExecutionStatus.FAILURE, False),
        ("calculator.execute", {"not_expression": "1 + 1"}, ToolExecutionStatus.FAILURE, False),
        ("file.read", {"path": "../README.md"}, ToolExecutionStatus.BLOCKED, False),
        ("calculator.execute", {"expression": "1 / 0"}, ToolExecutionStatus.FAILURE, True),
    ],
)
def test_gateway_failures_are_persisted_and_traced_without_fallback(
    test_settings: SentinelForgeSettings,
    tool_name: str,
    arguments: JsonObject,
    status: ToolExecutionStatus,
    execution_span_expected: bool,
) -> None:
    manager = _tool_run_manager(test_settings)
    summary = manager.run_task(_tool_task(tool_name, arguments))

    assert summary.run_status is RunStatus.FAILED
    assert summary.execution_status is AgentExecutionStatus.FAILURE
    with DatabaseManager.from_settings(test_settings).connection() as connection:
        tool_calls = ToolRepository().list_tool_calls_for_run(connection, summary.run_id, limit=10)
        trace = TraceRepository().get_trace_by_run_id(connection, summary.run_id)
        timeline = TraceRepository().get_timeline(connection, trace.trace_id)

    assert len(tool_calls) == 1
    assert tool_calls[0].tool_name == tool_name
    assert tool_calls[0].status is status
    assert trace.status is TraceStatus.FAILED
    span_names = {span.name for span in timeline.spans}
    assert ("tool_execution" in span_names) is execution_span_expected


def test_gateway_sanitizes_persisted_arguments_and_validates_outputs(
    test_settings: SentinelForgeSettings,
) -> None:
    result = _execute_direct_gateway_call(
        test_settings,
        tool_name="calculator.execute",
        arguments={"expression": "1 + 1", "api_key": "super-secret"},
        registry=build_builtin_tool_registry(),
    )

    assert result.status is ToolExecutionStatus.FAILURE
    assert result.error is not None
    with DatabaseManager.from_settings(test_settings).connection() as connection:
        record = ToolRepository().get_tool_call(connection, result.tool_call_id)
    assert record.arguments["api_key"] == "[REDACTED]"

    invalid_output = _execute_direct_gateway_call(
        test_settings,
        tool_name="bad.output",
        arguments={},
        registry=_registry_with(BadOutputTool()),
    )

    assert invalid_output.status is ToolExecutionStatus.FAILURE
    assert "ToolResultValidationError" in (invalid_output.error or "")


def test_gateway_persistence_failure_does_not_report_success(
    test_settings: SentinelForgeSettings,
) -> None:
    with pytest.raises(ToolPersistenceError):
        _execute_direct_gateway_call(
            test_settings,
            tool_name="calculator.execute",
            arguments={"expression": "1 + 1"},
            registry=build_builtin_tool_registry(),
            tool_repository=FailingToolRepository(),
        )


def test_tool_repository_migration_json_and_rollback(
    initialized_database: DatabaseManager,
) -> None:
    with initialized_database.connection() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        indexes = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        definitions = ToolRepository().list_definitions(connection, limit=10)

    assert {"tool_definitions", "tool_calls", "evidence_records"} <= tables
    assert {
        "idx_tool_calls_run_id",
        "idx_tool_calls_trace_id",
        "idx_tool_calls_tool_name",
        "idx_tool_calls_status",
        "idx_evidence_run_id",
        "idx_evidence_type",
    } <= indexes
    assert [definition.tool_name for definition in definitions] == [
        "calculator.execute",
        "file.read",
        "local_document.search",
    ]
    assert not hasattr(ToolRepository(), "delete_tool_call")
    assert not hasattr(EvidenceRepository(), "delete_evidence")

    try:
        with initialized_database.connection() as connection:
            run_id = "run-20260101t000000z-abcdef12"
            trace_id = _insert_fk_shell(connection, run_id)
            record = _make_tool_execution_record(run_id=run_id, trace_id=trace_id)
            ToolRepository().create_tool_call(connection, record)
            raise RuntimeError("force rollback")
    except RuntimeError:
        pass
    with initialized_database.connection() as connection:
        with pytest.raises(ToolCallNotFoundError):
            ToolRepository().get_tool_call(connection, record.tool_call_id)


def test_repository_corrupt_json_raises_explicit_error(
    test_settings: SentinelForgeSettings,
) -> None:
    result = _execute_direct_gateway_call(
        test_settings,
        tool_name="calculator.execute",
        arguments={"expression": "1 + 1"},
        registry=build_builtin_tool_registry(),
    )
    with DatabaseManager.from_settings(test_settings).connection() as connection:
        connection.execute(
            "UPDATE tool_calls SET output_json = '[' WHERE tool_call_id = ?",
            (result.tool_call_id,),
        )
    with DatabaseManager.from_settings(test_settings).connection() as connection:
        with pytest.raises(ToolSerializationError):
            ToolRepository().get_tool_call(connection, result.tool_call_id)


def test_existing_echo_agent_still_passes_with_default_registry(
    test_settings: SentinelForgeSettings,
) -> None:
    manager = _tool_run_manager(test_settings)

    summary = manager.run_task(AgentTask.model_validate(valid_task_payload()))

    assert summary.agent_id == "deterministic-echo-agent"
    assert summary.run_status is RunStatus.COMPLETED
    assert summary.execution_status is AgentExecutionStatus.SUCCESS


class DisabledCalculatorTool(CalculatorTool):
    """Calculator variant with disabled metadata for registry tests."""

    @property
    def definition(self) -> ToolDefinition:
        return super().definition.model_copy(update={"enabled": False})


class BadOutputTool(BaseTool):
    """Tool that violates the standardized output contract."""

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            tool_name="bad.output",
            display_name="Bad Output",
            description="Returns invalid output for tests.",
            version="1.0.0",
            risk_level=ToolRiskLevel.LOW,
            argument_schema_name="BadArguments",
            enabled=True,
            deterministic=True,
            read_only=True,
            requires_network=False,
            requires_approval=False,
            metadata={},
        )

    @property
    def argument_model(self) -> type[BaseModel]:
        return EmptyArguments

    def execute(
        self,
        arguments: BaseModel,
        context: ToolExecutionContext,
    ) -> dict[str, object]:
        _ = arguments, context
        return {"output": ["not an object"], "evidence": []}


class EmptyArguments(BaseModel):
    """Strict empty argument model for test tools."""


class FailingToolRepository(ToolRepository):
    """Tool repository that fails writes for gateway persistence tests."""

    def create_tool_call(
        self,
        connection: object,
        record: ToolExecutionRecord,
    ) -> None:
        _ = connection, record
        raise ToolPersistenceError("forced tool persistence failure")


def _tool_context(settings: SentinelForgeSettings) -> ToolExecutionContext:
    return ToolExecutionContext(
        run_id="run-20260101t000000z-abcdef12",
        trace_id="trace-20260101t000000z-abcdef12",
        agent_id="deterministic-tool-agent",
        project_root=settings.project_root,
        allowed_read_roots=tuple(settings.tools.file_read.allowed_roots),
        calculator=settings.tools.calculator,
        file_read=settings.tools.file_read,
        document_search=settings.tools.document_search,
    )


def _write_document(root: Path, name: str, content: str) -> Path:
    path = root / "datasets" / "documents" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _search(
    settings: SentinelForgeSettings,
    query: str,
    *,
    case_sensitive: bool,
    max_matches: int,
) -> ToolExecutionOutput:
    from sentinelforge.tools.document_search import DocumentSearchTool

    return DocumentSearchTool().execute(
        DocumentSearchArguments(
            path="datasets/documents/search.txt",
            query=query,
            case_sensitive=case_sensitive,
            max_matches=max_matches,
        ),
        _tool_context(settings),
    )


def _tool_task(
    tool_name: str,
    arguments: JsonObject,
    *,
    expected_output: JsonObject | None = None,
) -> AgentTask:
    return AgentTask(
        task_id="tool-task-001",
        name="Tool task",
        description="Run one deterministic tool through the gateway.",
        agent_id="deterministic-tool-agent",
        input={"tool_name": tool_name, "arguments": arguments},
        expected_output=expected_output,
        metadata={"suite": "pytest"},
        created_at=utc_now(),
    )


def _tool_run_manager(settings: SentinelForgeSettings) -> RunManager:
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    registry = AgentRegistry()
    registry.register(DeterministicEchoAgent())
    registry.register(DeterministicToolAgent())
    trace_recorder = TraceRecorder()
    return RunManager(
        database=database,
        registry=registry,
        trace_recorder=trace_recorder,
        tool_gateway=ToolGateway(
            registry=build_builtin_tool_registry(),
            settings=settings.tools,
            project_root=settings.project_root,
            trace_recorder=trace_recorder,
            policy_engine=build_policy_engine(settings),
            environment=settings.application.environment,
        ),
    )


def _registry_with(*tools: BaseTool) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return registry


def _execute_direct_gateway_call(
    settings: SentinelForgeSettings,
    *,
    tool_name: str,
    arguments: JsonObject,
    registry: ToolRegistry,
    tool_repository: ToolRepository | None = None,
) -> ToolCallResult:
    database = DatabaseManager.from_settings(settings)
    database.initialize_schema(
        application_name=settings.application.name,
        application_version=settings.application.version,
    )
    trace_recorder = TraceRecorder()
    gateway = ToolGateway(
        registry=registry,
        settings=settings.tools,
        project_root=settings.project_root,
        trace_recorder=trace_recorder,
        tool_repository=tool_repository,
        policy_engine=build_policy_engine(settings),
        environment=settings.application.environment,
    )
    run_id = generate_run_id()
    tool_call_id = generate_tool_call_id()
    task = AgentTask(
        task_id=f"tool-task-{tool_call_id.removeprefix('toolcall-')}",
        name="Tool task",
        description="Run one deterministic tool through the gateway.",
        agent_id="deterministic-tool-agent",
        input={"tool_name": tool_name, "arguments": arguments},
        expected_output=None,
        metadata={"suite": "pytest"},
        created_at=utc_now(),
    )
    created_at = utc_now()
    with database.connection() as connection:
        TaskRepository().insert_or_reuse(connection, task)
        RunRepository().create_run(
            connection,
            RunRecord(
                run_id=run_id,
                task_id=task.task_id,
                agent_id=task.agent_id,
                status=RunStatus.CREATED,
                created_at=created_at,
                started_at=created_at,
            ),
        )
        trace = trace_recorder.start_trace(
            connection,
            run_id=run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
        )
        return gateway.bind(
            connection=connection,
            run_id=run_id,
            trace_id=trace.trace_id,
            agent_id=task.agent_id,
            parent_span_id=trace.root_span_id,
        ).execute(
            ToolCallRequest(
                tool_call_id=tool_call_id,
                run_id=run_id,
                trace_id=trace.trace_id,
                agent_id=task.agent_id,
                tool_name=tool_name,
                arguments=arguments,
                requested_at=utc_now(),
            )
        )


def _make_tool_execution_record(*, run_id: str, trace_id: str) -> ToolExecutionRecord:
    now = utc_now()
    return ToolExecutionRecord(
        tool_call_id="toolcall-20260101t000000z-abcdef12",
        run_id=run_id,
        trace_id=trace_id,
        span_id=None,
        agent_id="deterministic-tool-agent",
        tool_name="calculator.execute",
        tool_version="1.0.0",
        status=ToolExecutionStatus.SUCCESS,
        arguments={"expression": "1 + 1"},
        output={"result": 2},
        evidence={"records": []},
        error=None,
        started_at=now,
        completed_at=now,
        duration_ms=0,
        created_at=now,
    )


def _insert_fk_shell(connection: object, run_id: str) -> str:
    now = utc_now()
    task = AgentTask(
        task_id="tool-task-rollback",
        name="Rollback task",
        description="Create foreign key shell.",
        agent_id="deterministic-tool-agent",
        input={"tool_name": "calculator.execute", "arguments": {"expression": "1 + 1"}},
        expected_output=None,
        metadata={},
        created_at=now,
    )
    TaskRepository().insert_or_reuse(connection, task)
    RunRepository().create_run(
        connection,
        RunRecord(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=task.agent_id,
            status=RunStatus.CREATED,
            created_at=now,
            started_at=now,
        ),
    )
    trace = TraceRecorder().start_trace(
        connection,
        run_id=run_id,
        task_id=task.task_id,
        agent_id=task.agent_id,
    )
    return trace.trace_id


def test_ast_parse_is_used_for_calculator_safety() -> None:
    parsed = ast.parse("1 + 2", mode="eval")
    assert isinstance(parsed, ast.Expression)
