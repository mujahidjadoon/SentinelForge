"""Controlled Tool Gateway orchestration."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ValidationError

from sentinelforge.approvals.models import ApprovalRequest, ApprovedExecutionContext
from sentinelforge.config.models import PolicySettings, ToolsSettings
from sentinelforge.exceptions import (
    PolicyApprovalRequiredError,
    PolicyDeniedError,
    PolicyEvaluationError,
    ToolArgumentValidationError,
    ToolExecutionError,
    ToolPersistenceError,
    ToolResultValidationError,
    ToolSafetyViolationError,
)
from sentinelforge.models.common import utc_now
from sentinelforge.models.enums import (
    AuditEventType,
    Environment,
    EvidenceType,
    PolicyDecisionType,
    PolicyEvaluationStatus,
    Severity,
    ToolExecutionStatus,
    ToolRiskLevel,
    TraceEventType,
)
from sentinelforge.models.json import JsonObject, json_dumps_canonical
from sentinelforge.models.trace import TraceSpan
from sentinelforge.policies.context import build_policy_evaluation_context
from sentinelforge.policies.engine import PolicyEngine
from sentinelforge.policies.models import PolicyDecision
from sentinelforge.storage.repositories.evidence_repository import EvidenceRepository
from sentinelforge.storage.repositories.policy_repository import PolicyRepository
from sentinelforge.storage.repositories.run_repository import RunRepository
from sentinelforge.storage.repositories.tool_repository import ToolRepository
from sentinelforge.tools.base import BaseTool, ToolExecutionContext
from sentinelforge.tools.models import (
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
from sentinelforge.tools.safety import (
    resolve_safe_text_file,
    validate_gateway_tool_invariants,
)
from sentinelforge.tracing.recorder import TraceRecorder
from sentinelforge.tracing.sanitizer import TraceSanitizer

if TYPE_CHECKING:
    from sentinelforge.approvals.service import ApprovalService


class ToolGateway:
    """Coordinate all approved local tool execution."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        settings: ToolsSettings,
        project_root: Path,
        trace_recorder: TraceRecorder,
        tool_repository: ToolRepository | None = None,
        evidence_repository: EvidenceRepository | None = None,
        policy_engine: PolicyEngine | None = None,
        policy_repository: PolicyRepository | None = None,
        approval_service: ApprovalService | None = None,
        run_repository: RunRepository | None = None,
        sanitizer: TraceSanitizer | None = None,
        environment: Environment = Environment.DEVELOPMENT,
    ) -> None:
        self.registry = registry
        self.settings = settings
        self.project_root = project_root
        self.trace_recorder = trace_recorder
        self.tool_repository = tool_repository or ToolRepository()
        self.evidence_repository = evidence_repository or EvidenceRepository()
        self.policy_repository = policy_repository or PolicyRepository()
        self.run_repository = run_repository or RunRepository()
        self.approval_service = approval_service
        self.policy_engine = policy_engine or PolicyEngine.unavailable(
            reason="Policy engine was not injected; failing closed.",
            settings=PolicySettings(),
        )
        self.sanitizer = sanitizer or TraceSanitizer()
        self.environment = environment

    def bind(
        self,
        *,
        connection: sqlite3.Connection,
        run_id: str,
        trace_id: str,
        agent_id: str,
        parent_span_id: str | None,
    ) -> BoundToolGateway:
        """Return a narrow gateway interface bound to one run transaction."""
        return BoundToolGateway(
            gateway=self,
            connection=connection,
            run_id=run_id,
            trace_id=trace_id,
            agent_id=agent_id,
            parent_span_id=parent_span_id,
        )


@dataclass(frozen=True)
class BoundToolGateway:
    """Narrow run-bound gateway interface safe to pass to an agent."""

    gateway: ToolGateway
    connection: sqlite3.Connection
    run_id: str
    trace_id: str
    agent_id: str
    parent_span_id: str | None

    def execute(self, request: ToolCallRequest) -> ToolCallResult:
        """Execute one requested tool through the controlled gateway."""
        return self._execute_internal(request, approved_context=None)

    def execute_approved(
        self,
        request: ToolCallRequest,
        approved_context: ApprovedExecutionContext,
    ) -> ToolCallResult:
        """Execute one approved resume through the controlled gateway path."""
        return self._execute_internal(request, approved_context=approved_context)

    def _execute_internal(
        self,
        request: ToolCallRequest,
        *,
        approved_context: ApprovedExecutionContext | None,
    ) -> ToolCallResult:
        """Execute one requested tool through the controlled gateway."""
        if (
            request.run_id != self.run_id
            or request.trace_id != self.trace_id
            or request.agent_id != self.agent_id
        ):
            msg = "Tool request context does not match bound gateway context"
            raise ToolArgumentValidationError(msg)

        started_at = utc_now()
        tool_call_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=request.trace_id,
            parent_span_id=self.parent_span_id,
            name="tool_call",
            component="tool_gateway",
            operation="execute_tool_call",
            attributes={
                "tool_call_id": request.tool_call_id,
                "tool_name": request.tool_name,
                "argument_keys": sorted(request.arguments),
            },
            start_event_type=TraceEventType.TOOL_REQUESTED,
        )
        tool: BaseTool | None = None
        validated_arguments: BaseModel | None = None
        definition = _unknown_definition(request.tool_name)
        output = ToolExecutionOutput(output={}, evidence=[])

        try:
            self._check_argument_json_size(request.arguments)
            tool = self._lookup_tool(request, tool_call_span)
            definition = tool.definition
            validated_arguments = self._validate_arguments(request, tool, tool_call_span)
            self._validate_safety(definition, validated_arguments, tool_call_span)
            policy_decision = self._evaluate_policy(
                request,
                definition,
                validated_arguments,
                tool_call_span,
            )
            if policy_decision.decision is not PolicyDecisionType.ALLOW:
                if _approved_context_can_execute(policy_decision, approved_context):
                    self.gateway.trace_recorder.record_event(
                        self.connection,
                        trace_id=request.trace_id,
                        span_id=tool_call_span.span_id,
                        event_type=TraceEventType.APPROVAL_POLICY_REEVALUATION_COMPLETED,
                        severity=Severity.INFO,
                        component="approval_service",
                        message="Approved execution policy re-evaluation compatible.",
                        attributes={
                            "approval_request_id": approved_context.approval_request_id
                            if approved_context is not None
                            else "",
                            "current_policy_decision_id": policy_decision.policy_decision_id,
                            "current_decision": policy_decision.decision.value,
                        },
                    )
                else:
                    return self._handled_policy_block(
                        request=request,
                        definition=definition,
                        tool_call_span=tool_call_span,
                        started_at=started_at,
                        decision=policy_decision,
                        validated_arguments=validated_arguments,
                    )
            if (
                policy_decision.decision is PolicyDecisionType.ALLOW
                and approved_context is not None
            ):
                self.gateway.trace_recorder.record_event(
                    self.connection,
                    trace_id=request.trace_id,
                    span_id=tool_call_span.span_id,
                    event_type=TraceEventType.APPROVAL_POLICY_REEVALUATION_COMPLETED,
                    severity=Severity.INFO,
                    component="approval_service",
                    message="Approved execution policy re-evaluation allowed.",
                    attributes={
                        "approval_request_id": approved_context.approval_request_id,
                        "current_policy_decision_id": policy_decision.policy_decision_id,
                        "current_decision": policy_decision.decision.value,
                    },
                )
            output = self._execute_tool(tool, validated_arguments, tool_call_span)
            self._check_output_json_size(output.output)
            evidence = self._create_evidence(output.evidence, tool_call_span)
            completed_at = utc_now()
            result = _result_from_parts(
                request=request,
                status=ToolExecutionStatus.SUCCESS,
                output=output.output,
                evidence=evidence,
                error=None,
                started_at=started_at,
                completed_at=completed_at,
            )
            self._persist_result(request, definition, tool_call_span, result)
            self._record_result_event(result, tool_call_span)
            self.gateway.trace_recorder.complete_span(
                self.connection,
                span_id=tool_call_span.span_id,
                completion_event_type=TraceEventType.TOOL_EXECUTION_COMPLETED,
                attributes={
                    "tool_call_id": request.tool_call_id,
                    "tool_name": request.tool_name,
                    "status": result.status.value,
                    "evidence_count": len(output.evidence),
                },
            )
            return result
        except ToolSafetyViolationError as exc:
            return self._handled_failure(
                request=request,
                definition=definition,
                tool_call_span=tool_call_span,
                started_at=started_at,
                status=ToolExecutionStatus.BLOCKED,
                error=exc,
            )
        except PolicyEvaluationError as exc:
            return self._handled_failure(
                request=request,
                definition=definition,
                tool_call_span=tool_call_span,
                started_at=started_at,
                status=ToolExecutionStatus.BLOCKED,
                error=exc,
            )
        except (ToolArgumentValidationError, ToolExecutionError, ToolResultValidationError) as exc:
            return self._handled_failure(
                request=request,
                definition=definition,
                tool_call_span=tool_call_span,
                started_at=started_at,
                status=ToolExecutionStatus.FAILURE,
                error=exc,
            )

    def _lookup_tool(self, request: ToolCallRequest, parent_span: TraceSpan) -> BaseTool:
        lookup_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=request.trace_id,
            parent_span_id=parent_span.span_id,
            name="tool_lookup",
            component="tool_gateway",
            operation="registry.get",
            attributes={"tool_call_id": request.tool_call_id, "tool_name": request.tool_name},
            start_event_type=TraceEventType.TOOL_LOOKUP_STARTED,
        )
        try:
            tool = self.gateway.registry.get(request.tool_name)
        except Exception as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=lookup_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.TOOL_LOOKUP_FAILED,
            )
            if isinstance(exc, ToolExecutionError):
                raise
            msg = str(exc)
            raise ToolExecutionError(msg) from exc
        self.gateway.trace_recorder.complete_span(
            self.connection,
            span_id=lookup_span.span_id,
            completion_event_type=TraceEventType.TOOL_LOOKUP_COMPLETED,
            attributes={
                "tool_name": tool.definition.tool_name,
                "tool_version": tool.definition.version,
            },
        )
        return tool

    def _validate_arguments(
        self,
        request: ToolCallRequest,
        tool: BaseTool,
        parent_span: TraceSpan,
    ) -> BaseModel:
        validation_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=request.trace_id,
            parent_span_id=parent_span.span_id,
            name="argument_validation",
            component="tool_gateway",
            operation="argument_model.validate",
            attributes={"tool_call_id": request.tool_call_id, "tool_name": request.tool_name},
            start_event_type=TraceEventType.TOOL_ARGUMENT_VALIDATION_STARTED,
        )
        try:
            arguments = tool.argument_model.model_validate(request.arguments)
        except (TypeError, ValidationError) as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=validation_span.span_id,
                error="Tool argument validation failed.",
                failure_event_type=TraceEventType.TOOL_ARGUMENT_VALIDATION_FAILED,
            )
            msg = f"Tool argument validation failed: {exc}"
            raise ToolArgumentValidationError(msg) from exc
        self.gateway.trace_recorder.complete_span(
            self.connection,
            span_id=validation_span.span_id,
            completion_event_type=TraceEventType.TOOL_ARGUMENT_VALIDATION_COMPLETED,
            attributes={"argument_schema": tool.definition.argument_schema_name},
        )
        return arguments

    def _validate_safety(
        self,
        definition: ToolDefinition,
        arguments: BaseModel,
        parent_span: TraceSpan,
    ) -> None:
        safety_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=parent_span.trace_id,
            parent_span_id=parent_span.span_id,
            name="safety_validation",
            component="tool_gateway",
            operation="gateway_safety.validate",
            attributes={"tool_name": definition.tool_name},
            start_event_type=TraceEventType.TOOL_SAFETY_VALIDATION_STARTED,
        )
        try:
            validate_gateway_tool_invariants(definition)
            context = self._execution_context()
            if isinstance(arguments, FileReadArguments):
                resolve_safe_text_file(arguments, context)
            elif isinstance(arguments, DocumentSearchArguments):
                resolve_safe_text_file(
                    FileReadArguments(path=arguments.path, encoding="utf-8", max_bytes=None),
                    context,
                )
        except ToolSafetyViolationError as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=safety_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.TOOL_SAFETY_VALIDATION_FAILED,
            )
            raise
        self.gateway.trace_recorder.complete_span(
            self.connection,
            span_id=safety_span.span_id,
            completion_event_type=TraceEventType.TOOL_SAFETY_VALIDATION_COMPLETED,
            attributes={"tool_name": definition.tool_name},
        )

    def _evaluate_policy(
        self,
        request: ToolCallRequest,
        definition: ToolDefinition,
        arguments: BaseModel,
        parent_span: TraceSpan,
    ) -> PolicyDecision:
        policy_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=parent_span.trace_id,
            parent_span_id=parent_span.span_id,
            name="policy_evaluation",
            component="policy_engine",
            operation="policy_engine.evaluate",
            attributes={"tool_call_id": request.tool_call_id, "tool_name": definition.tool_name},
            start_event_type=TraceEventType.POLICY_EVALUATION_STARTED,
        )
        try:
            context = build_policy_evaluation_context(
                request=request,
                definition=definition,
                arguments=arguments,
                execution_context=self._execution_context(),
                environment=self.gateway.environment,
            )
            self.gateway.trace_recorder.record_event(
                self.connection,
                trace_id=request.trace_id,
                span_id=policy_span.span_id,
                event_type=TraceEventType.POLICY_CONTEXT_CREATED,
                severity=Severity.INFO,
                component="policy_engine",
                message="Policy context created.",
                attributes={
                    "tool_call_id": request.tool_call_id,
                    "tool_name": definition.tool_name,
                    "argument_keys": sorted(context.normalized_arguments),
                    "resolved_relative_path": context.resolved_relative_path,
                },
            )
            decision = self.gateway.policy_engine.evaluate(context, request.tool_call_id)
            self._record_policy_rule_events(decision, policy_span)
            self._persist_policy_decision(decision, policy_span)
            self._record_policy_audit(decision)
        except Exception as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=policy_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.POLICY_EVALUATION_FAILED,
            )
            if isinstance(exc, PolicyEvaluationError):
                raise
            msg = "Policy evaluation failed closed before tool execution."
            raise PolicyEvaluationError(msg) from exc

        attributes = _policy_trace_attributes(decision)
        if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=policy_span.span_id,
                error=decision.reason,
                failure_event_type=TraceEventType.POLICY_EVALUATION_FAILED,
                attributes=attributes,
            )
        else:
            self.gateway.trace_recorder.complete_span(
                self.connection,
                span_id=policy_span.span_id,
                completion_event_type=_policy_decision_event_type(decision),
                attributes=attributes,
            )
        return decision

    def _record_policy_rule_events(
        self,
        decision: PolicyDecision,
        policy_span: TraceSpan,
    ) -> None:
        if decision.matched_rule_ids:
            self.gateway.trace_recorder.record_event(
                self.connection,
                trace_id=decision.trace_id,
                span_id=policy_span.span_id,
                event_type=TraceEventType.POLICY_RULE_MATCHED,
                severity=Severity.INFO,
                component="policy_engine",
                message="Policy rules matched.",
                attributes={
                    "matched_rule_ids": decision.matched_rule_ids,
                    "matched_rule_count": len(decision.matched_rule_ids),
                },
            )
            self.gateway.trace_recorder.record_event(
                self.connection,
                trace_id=decision.trace_id,
                span_id=policy_span.span_id,
                event_type=TraceEventType.POLICY_CONFLICT_RESOLVED,
                severity=Severity.INFO,
                component="policy_engine",
                message="Policy conflict resolution completed.",
                attributes={
                    "winning_rule_id": decision.winning_rule_id,
                    "decision": decision.decision.value,
                },
            )
            return
        self.gateway.trace_recorder.record_event(
            self.connection,
            trace_id=decision.trace_id,
            span_id=policy_span.span_id,
            event_type=TraceEventType.POLICY_RULE_NOT_MATCHED,
            severity=Severity.WARNING,
            component="policy_engine",
            message="No policy rules matched.",
            attributes={"decision": decision.decision.value},
        )

    def _persist_policy_decision(
        self,
        decision: PolicyDecision,
        policy_span: TraceSpan,
    ) -> None:
        if not self._should_record_policy_decision(decision):
            return
        try:
            self.gateway.policy_repository.create_policy_decision(
                self.connection,
                decision,
                created_at=utc_now(),
            )
        except Exception as exc:
            msg = "Could not persist policy decision; failing closed."
            raise PolicyEvaluationError(msg) from exc
        self.gateway.trace_recorder.record_event(
            self.connection,
            trace_id=decision.trace_id,
            span_id=policy_span.span_id,
            event_type=TraceEventType.POLICY_DECISION_RECORDED,
            severity=Severity.INFO,
            component="policy_engine",
            message="Policy decision recorded.",
            attributes={
                "policy_decision_id": decision.policy_decision_id,
                "decision": decision.decision.value,
            },
        )

    def _should_record_policy_decision(self, decision: PolicyDecision) -> bool:
        settings = self.gateway.policy_engine.settings
        if decision.decision is PolicyDecisionType.ALLOW:
            return settings.record_allow_decisions
        if decision.decision is PolicyDecisionType.DENY:
            return settings.record_deny_decisions
        return settings.record_approval_required_decisions

    def _record_policy_audit(self, decision: PolicyDecision) -> None:
        event_type = _policy_audit_event_type(decision)
        severity = _policy_audit_severity(decision)
        agent_id = decision.context_summary.get("agent_id")
        tool_name = decision.context_summary.get("tool_name")
        self.gateway.run_repository.record_audit_event(
            self.connection,
            event_type=event_type,
            severity=severity,
            message=_policy_audit_message(decision),
            details={
                "policy_decision_id": decision.policy_decision_id,
                "run_id": decision.run_id,
                "trace_id": decision.trace_id,
                "tool_call_id": decision.tool_call_id,
                "agent_id": agent_id if isinstance(agent_id, str) else self.agent_id,
                "tool_name": tool_name if isinstance(tool_name, str) else "<unknown>",
                "decision": decision.decision.value,
                "evaluation_status": decision.evaluation_status.value,
                "winning_rule_id": decision.winning_rule_id,
            },
        )

    def _execute_tool(
        self,
        tool: BaseTool,
        arguments: BaseModel,
        parent_span: TraceSpan,
    ) -> ToolExecutionOutput:
        execution_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=parent_span.trace_id,
            parent_span_id=parent_span.span_id,
            name="tool_execution",
            component="tool_gateway",
            operation=tool.definition.tool_name,
            attributes={"tool_name": tool.definition.tool_name},
            start_event_type=TraceEventType.TOOL_EXECUTION_STARTED,
        )
        try:
            output = ToolExecutionOutput.model_validate(
                tool.execute(arguments, self._execution_context())
            )
        except ToolSafetyViolationError as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=execution_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.TOOL_SAFETY_VALIDATION_FAILED,
            )
            raise
        except ToolExecutionError as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=execution_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.TOOL_EXECUTION_FAILED,
            )
            raise
        except (TypeError, ValidationError) as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=execution_span.span_id,
                error="Tool returned invalid output.",
                failure_event_type=TraceEventType.TOOL_EXECUTION_FAILED,
            )
            msg = "Tool returned invalid standardized output"
            raise ToolResultValidationError(msg) from exc
        except Exception as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=execution_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.TOOL_EXECUTION_FAILED,
            )
            msg = f"Tool execution failed: {exc.__class__.__name__}"
            raise ToolExecutionError(msg) from exc
        self.gateway.trace_recorder.complete_span(
            self.connection,
            span_id=execution_span.span_id,
            completion_event_type=TraceEventType.TOOL_EXECUTION_COMPLETED,
            attributes={"tool_name": tool.definition.tool_name},
        )
        return output

    def _create_evidence(
        self,
        evidence_records: list[ToolEvidence],
        parent_span: TraceSpan,
    ) -> JsonObject:
        evidence_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=parent_span.trace_id,
            parent_span_id=parent_span.span_id,
            name="evidence_creation",
            component="tool_gateway",
            operation="evidence.prepare",
            attributes={"evidence_count": len(evidence_records)},
            start_event_type=TraceEventType.EVIDENCE_CREATED,
        )
        evidence_json: JsonObject = {
            "records": [record.model_dump(mode="json") for record in evidence_records]
        }
        self.gateway.trace_recorder.complete_span(
            self.connection,
            span_id=evidence_span.span_id,
            completion_event_type=TraceEventType.SPAN_COMPLETED,
            attributes={"evidence_count": len(evidence_records)},
        )
        return evidence_json

    def _persist_result(
        self,
        request: ToolCallRequest,
        definition: ToolDefinition,
        parent_span: TraceSpan,
        result: ToolCallResult,
    ) -> None:
        persistence_span = self.gateway.trace_recorder.start_span(
            self.connection,
            trace_id=request.trace_id,
            parent_span_id=parent_span.span_id,
            name="tool_persistence",
            component="tool_gateway",
            operation="persist_tool_call",
            attributes={"tool_call_id": request.tool_call_id, "tool_name": request.tool_name},
            start_event_type=TraceEventType.PERSISTENCE_STARTED,
        )
        try:
            record = ToolExecutionRecord(
                tool_call_id=result.tool_call_id,
                run_id=result.run_id,
                trace_id=result.trace_id,
                span_id=parent_span.span_id,
                agent_id=result.agent_id,
                tool_name=result.tool_name,
                tool_version=definition.version,
                status=result.status,
                arguments=self.gateway.sanitizer.sanitize_attributes(request.arguments),
                output=result.output,
                evidence=result.evidence,
                error=result.error,
                started_at=result.started_at,
                completed_at=result.completed_at,
                duration_ms=result.duration_ms,
                created_at=utc_now(),
            )
            self.gateway.tool_repository.create_tool_call(self.connection, record)
            for evidence_payload in _evidence_payloads(result.evidence):
                evidence_record = _evidence_from_json_payload(evidence_payload)
                self.gateway.evidence_repository.create_evidence(
                    self.connection,
                    evidence_record,
                    run_id=result.run_id,
                    trace_id=result.trace_id,
                    tool_call_id=result.tool_call_id,
                )
        except Exception as exc:
            self.gateway.trace_recorder.fail_span(
                self.connection,
                span_id=persistence_span.span_id,
                error=exc,
                failure_event_type=TraceEventType.PERSISTENCE_FAILED,
            )
            if isinstance(exc, ToolPersistenceError):
                raise
            msg = f"Could not persist tool call: {request.tool_call_id}"
            raise ToolPersistenceError(msg) from exc
        self.gateway.trace_recorder.complete_span(
            self.connection,
            span_id=persistence_span.span_id,
            completion_event_type=TraceEventType.PERSISTENCE_COMPLETED,
            attributes={"tool_call_id": request.tool_call_id},
        )

    def _handled_failure(
        self,
        *,
        request: ToolCallRequest,
        definition: ToolDefinition,
        tool_call_span: TraceSpan,
        started_at: datetime,
        status: ToolExecutionStatus,
        error: Exception,
    ) -> ToolCallResult:
        completed_at = utc_now()
        safe_error = self.gateway.sanitizer.sanitize_error(error)
        result = _result_from_parts(
            request=request,
            status=status,
            output={},
            evidence={"records": []},
            error=safe_error,
            started_at=started_at,
            completed_at=completed_at,
        )
        self._persist_result(request, definition, tool_call_span, result)
        self._record_result_event(result, tool_call_span)
        self.gateway.trace_recorder.fail_span(
            self.connection,
            span_id=tool_call_span.span_id,
            error=safe_error,
            failure_event_type=TraceEventType.TOOL_EXECUTION_FAILED,
            attributes={"tool_call_id": request.tool_call_id, "status": result.status.value},
        )
        return result

    def _handled_policy_block(
        self,
        *,
        request: ToolCallRequest,
        definition: ToolDefinition,
        tool_call_span: TraceSpan,
        started_at: datetime,
        decision: PolicyDecision,
        validated_arguments: BaseModel,
    ) -> ToolCallResult:
        completed_at = utc_now()
        error = _policy_block_error(decision)
        safe_error = self.gateway.sanitizer.sanitize_error(error)
        approval_request = self._create_approval_request(
            request=request,
            definition=definition,
            decision=decision,
            validated_arguments=validated_arguments,
        )
        output = _policy_block_output(decision, approval_request)
        self._check_output_json_size(output)
        result = _result_from_parts(
            request=request,
            status=ToolExecutionStatus.BLOCKED,
            output=output,
            evidence={"records": []},
            error=safe_error,
            started_at=started_at,
            completed_at=completed_at,
        )
        self._persist_result(request, definition, tool_call_span, result)
        self._record_result_event(result, tool_call_span)
        self.gateway.trace_recorder.fail_span(
            self.connection,
            span_id=tool_call_span.span_id,
            error=safe_error,
            failure_event_type=_policy_decision_event_type(decision),
            attributes={
                "tool_call_id": request.tool_call_id,
                "status": result.status.value,
                "policy_decision_id": decision.policy_decision_id,
                "decision": decision.decision.value,
            },
        )
        return result

    def _create_approval_request(
        self,
        *,
        request: ToolCallRequest,
        definition: ToolDefinition,
        decision: PolicyDecision,
        validated_arguments: BaseModel,
    ) -> ApprovalRequest | None:
        if (
            decision.decision is not PolicyDecisionType.REQUIRE_APPROVAL
            or self.gateway.approval_service is None
        ):
            return None
        return self.gateway.approval_service.create_request_for_policy_decision(
            self.connection,
            decision=decision,
            definition=definition,
            request=request,
            validated_arguments=validated_arguments,
        )

    def _record_result_event(self, result: ToolCallResult, span: TraceSpan) -> None:
        severity = (
            Severity.INFO
            if result.status is ToolExecutionStatus.SUCCESS
            else Severity.ERROR
        )
        self.gateway.trace_recorder.record_event(
            self.connection,
            trace_id=result.trace_id,
            span_id=span.span_id,
            event_type=TraceEventType.TOOL_RESULT_RECORDED,
            severity=severity,
            component="tool_gateway",
            message="Tool result recorded.",
            attributes={
                "tool_call_id": result.tool_call_id,
                "tool_name": result.tool_name,
                "status": result.status.value,
                "evidence_count": len(_evidence_payloads(result.evidence)),
            },
        )

    def _execution_context(self) -> ToolExecutionContext:
        return ToolExecutionContext(
            run_id=self.run_id,
            trace_id=self.trace_id,
            agent_id=self.agent_id,
            project_root=self.gateway.project_root,
            allowed_read_roots=tuple(self.gateway.settings.file_read.allowed_roots),
            calculator=self.gateway.settings.calculator,
            file_read=self.gateway.settings.file_read,
            document_search=self.gateway.settings.document_search,
        )

    def _check_argument_json_size(self, arguments: JsonObject) -> None:
        encoded = json_dumps_canonical(arguments)
        if len(encoded.encode("utf-8")) > self.gateway.settings.maximum_argument_json_bytes:
            msg = "Tool arguments exceed configured JSON byte limit"
            raise ToolArgumentValidationError(msg)

    def _check_output_json_size(self, output: JsonObject) -> None:
        encoded = json.dumps(output, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > self.gateway.settings.maximum_output_json_bytes:
            msg = "Tool output exceeds configured JSON byte limit"
            raise ToolResultValidationError(msg)


def _result_from_parts(
    *,
    request: ToolCallRequest,
    status: ToolExecutionStatus,
    output: JsonObject,
    evidence: JsonObject,
    error: str | None,
    started_at: datetime,
    completed_at: datetime,
) -> ToolCallResult:
    return ToolCallResult(
        tool_call_id=request.tool_call_id,
        run_id=request.run_id,
        trace_id=request.trace_id,
        agent_id=request.agent_id,
        tool_name=request.tool_name,
        status=status,
        output=output,
        error=error,
        evidence=evidence,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=max(0, int((completed_at - started_at).total_seconds() * 1000)),
    )


def _unknown_definition(tool_name: str) -> ToolDefinition:
    return ToolDefinition(
        tool_name=tool_name,
        display_name="Unknown Tool",
        description="Unregistered requested tool.",
        version="unknown",
        risk_level=ToolRiskLevel.HIGH,
        argument_schema_name="UnknownArguments",
        enabled=False,
        deterministic=False,
        read_only=False,
        requires_network=False,
        requires_approval=False,
        metadata={"registered": False},
    )


def _policy_decision_event_type(decision: PolicyDecision) -> TraceEventType:
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return TraceEventType.POLICY_EVALUATION_FAILED
    if decision.decision is PolicyDecisionType.ALLOW:
        return TraceEventType.POLICY_DECISION_ALLOW
    if decision.decision is PolicyDecisionType.DENY:
        return TraceEventType.POLICY_DECISION_DENY
    return TraceEventType.POLICY_DECISION_REQUIRE_APPROVAL


def _policy_audit_event_type(decision: PolicyDecision) -> AuditEventType:
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return AuditEventType.POLICY_EVALUATION_ERROR
    if decision.decision is PolicyDecisionType.ALLOW:
        return AuditEventType.POLICY_ALLOWED
    if decision.decision is PolicyDecisionType.DENY:
        return AuditEventType.POLICY_DENIED
    return AuditEventType.POLICY_APPROVAL_REQUIRED


def _policy_audit_severity(decision: PolicyDecision) -> Severity:
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return Severity.CRITICAL
    if decision.decision is PolicyDecisionType.ALLOW:
        return Severity.INFO
    if decision.decision is PolicyDecisionType.DENY:
        return Severity.ERROR
    return Severity.WARNING


def _policy_audit_message(decision: PolicyDecision) -> str:
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return "Policy evaluation failed closed."
    if decision.decision is PolicyDecisionType.ALLOW:
        return "Tool call allowed by policy."
    if decision.decision is PolicyDecisionType.DENY:
        return "Tool call denied by policy."
    return "Tool call requires approval by policy."


def _policy_trace_attributes(decision: PolicyDecision) -> JsonObject:
    return {
        "policy_decision_id": decision.policy_decision_id,
        "policy_set_id": decision.policy_set_id,
        "policy_set_version": decision.policy_set_version,
        "decision": decision.decision.value,
        "evaluation_status": decision.evaluation_status.value,
        "matched_rule_ids": decision.matched_rule_ids,
        "winning_rule_id": decision.winning_rule_id,
        "reason": decision.reason,
    }


def _policy_block_error(decision: PolicyDecision) -> Exception:
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return PolicyEvaluationError(decision.reason)
    if decision.decision is PolicyDecisionType.DENY:
        return PolicyDeniedError(decision.reason)
    return PolicyApprovalRequiredError(decision.reason)


def _policy_block_output(
    decision: PolicyDecision,
    approval_request: ApprovalRequest | None = None,
) -> JsonObject:
    pending_approval = None
    if decision.approval_requirement is not None:
        pending_approval = decision.approval_requirement.model_dump(mode="json")
    approval_payload = None
    if approval_request is not None:
        approval_payload = {
            "approval_request_id": approval_request.approval_request_id,
            "approval_status": approval_request.status.value,
            "approval_expires_at": approval_request.expires_at.isoformat().replace(
                "+00:00",
                "Z",
            ),
            "request_fingerprint": approval_request.request_fingerprint,
        }
    payload: JsonObject = {
        "policy_decision": {
            "policy_decision_id": decision.policy_decision_id,
            "policy_set_id": decision.policy_set_id,
            "policy_set_version": decision.policy_set_version,
            "decision": decision.decision.value,
            "evaluation_status": decision.evaluation_status.value,
            "matched_rule_ids": decision.matched_rule_ids,
            "winning_rule_id": decision.winning_rule_id,
            "reason": decision.reason,
            "risk_level": decision.risk_level.value,
        },
        "pending_approval": pending_approval,
        "tool_executed": False,
    }
    if approval_payload is not None:
        payload.update(approval_payload)
    return payload


def _approved_context_can_execute(
    decision: PolicyDecision,
    approved_context: ApprovedExecutionContext | None,
) -> bool:
    if approved_context is None:
        return False
    if decision.evaluation_status is PolicyEvaluationStatus.ERROR:
        return False
    return (
        decision.decision is PolicyDecisionType.REQUIRE_APPROVAL
        and approved_context.original_decision is PolicyDecisionType.REQUIRE_APPROVAL
    )


def _evidence_from_json_payload(payload: object) -> ToolEvidence:
    """Rehydrate strict evidence models from persisted JSON-mode payloads."""
    if not isinstance(payload, dict):
        msg = "Evidence payload must be a JSON object"
        raise ToolResultValidationError(msg)
    normalized = dict(payload)
    evidence_type = normalized.get("evidence_type")
    if isinstance(evidence_type, str):
        normalized["evidence_type"] = EvidenceType(evidence_type)
    return ToolEvidence.model_validate(normalized)


def _evidence_payloads(evidence: JsonObject) -> list[object]:
    records = evidence.get("records", [])
    if not isinstance(records, list):
        msg = "Tool evidence records must be a list"
        raise ToolResultValidationError(msg)
    return records
