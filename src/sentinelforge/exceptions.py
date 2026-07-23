"""Custom exceptions used by the SentinelForge foundation."""

from __future__ import annotations


class SentinelForgeError(Exception):
    """Base exception for SentinelForge errors."""


class ConfigurationError(SentinelForgeError):
    """Raised when configuration cannot be loaded or validated."""


class ConfigFileError(ConfigurationError):
    """Raised when a configuration file cannot be read."""


class ConfigValidationError(ConfigurationError):
    """Raised when typed configuration validation fails."""


class PathSecurityError(ConfigurationError):
    """Raised when a configured path violates filesystem safety rules."""


class DatabaseError(SentinelForgeError):
    """Raised when SQLite storage cannot complete a required operation."""


class DatabaseConnectionError(DatabaseError):
    """Raised when SQLite cannot be opened or configured safely."""


class AgentError(SentinelForgeError):
    """Raised when the agent adapter layer cannot complete an operation."""


class AgentNotFoundError(AgentError):
    """Raised when a requested registered agent cannot be found."""


class DuplicateAgentError(AgentError):
    """Raised when registering an agent ID that is already present."""


class TaskValidationError(SentinelForgeError):
    """Raised when an untrusted task file or task payload is invalid."""


class TaskConflictError(SentinelForgeError):
    """Raised when a reused task ID has materially different content."""


class InvalidRunTransitionError(SentinelForgeError):
    """Raised when a run lifecycle transition is not allowed."""


class AgentExecutionError(AgentError):
    """Raised when an agent adapter fails during execution."""


class RunPersistenceError(DatabaseError):
    """Raised when run persistence cannot complete transactionally."""


class RunNotFoundError(DatabaseError):
    """Raised when a stored run cannot be found."""


class TraceError(SentinelForgeError):
    """Base exception for structured trace failures."""


class TraceNotFoundError(TraceError):
    """Raised when a trace cannot be found."""


class TraceAlreadyCompletedError(TraceError):
    """Raised when a completed trace is modified as active."""


class TraceAlreadyFailedError(TraceError):
    """Raised when a failed trace is modified as active."""


class SpanNotFoundError(TraceError):
    """Raised when a trace span cannot be found."""


class SpanAlreadyCompletedError(TraceError):
    """Raised when a completed span is modified as active."""


class InvalidSpanRelationshipError(TraceError):
    """Raised when span parent/child relationships are invalid."""


class InvalidTraceOperationError(TraceError):
    """Raised when a trace lifecycle operation is not allowed."""


class TracePersistenceError(DatabaseError):
    """Raised when trace persistence cannot complete transactionally."""


class TraceSerializationError(TracePersistenceError):
    """Raised when persisted trace JSON cannot be decoded safely."""


class TraceExportError(TraceError):
    """Raised when a trace export cannot be written safely."""


class TraceSizeLimitError(TraceError):
    """Raised when sanitized trace metadata exceeds configured limits."""


class ToolError(SentinelForgeError):
    """Base exception for controlled tool gateway failures."""


class ToolNotFoundError(ToolError):
    """Raised when a registered tool cannot be found."""


class DuplicateToolError(ToolError):
    """Raised when a tool name is registered more than once."""


class ToolDisabledError(ToolError):
    """Raised when a disabled tool is requested for execution."""


class ToolArgumentValidationError(ToolError):
    """Raised when tool arguments fail strict schema validation."""


class ToolSafetyViolationError(ToolError):
    """Raised when gateway safety invariants block a tool call."""


class ToolExecutionError(ToolError):
    """Raised when a tool implementation cannot complete."""


class ToolResultValidationError(ToolError):
    """Raised when a tool returns an invalid standardized result."""


class ToolPersistenceError(DatabaseError):
    """Raised when tool-call persistence cannot complete transactionally."""


class ToolSerializationError(ToolPersistenceError):
    """Raised when persisted tool JSON cannot be decoded safely."""


class ToolCallNotFoundError(ToolPersistenceError):
    """Raised when a stored tool call cannot be found."""


class EvidenceNotFoundError(ToolPersistenceError):
    """Raised when a stored evidence record cannot be found."""


class CalculatorExpressionError(ToolExecutionError):
    """Raised when a calculator expression is invalid or unsafe."""


class FileAccessDeniedError(ToolSafetyViolationError):
    """Raised when file access is outside approved roots."""


class FileTooLargeError(ToolSafetyViolationError):
    """Raised when a file exceeds configured byte limits."""


class BinaryFileError(ToolSafetyViolationError):
    """Raised when a tool rejects likely binary file content."""


class UnsupportedEncodingError(ToolSafetyViolationError):
    """Raised when a requested text encoding is not allowed."""


class DocumentSearchError(ToolExecutionError):
    """Raised when deterministic local document search cannot complete."""


class PolicyError(SentinelForgeError):
    """Base exception for deterministic policy engine failures."""


class PolicyConfigurationError(PolicyError):
    """Raised when policy configuration cannot be loaded safely."""


class PolicyValidationError(PolicyError):
    """Raised when a policy file fails strict validation."""


class PolicySetConflictError(PolicyError):
    """Raised when a policy set version conflicts with stored content."""


class PolicyRuleConflictError(PolicyError):
    """Raised when policy rules contain an unsafe conflict."""


class PolicyEvaluationError(PolicyError):
    """Raised when policy evaluation cannot complete."""


class PolicyDecisionNotFoundError(PolicyError):
    """Raised when a stored policy decision cannot be found."""


class PolicyDeniedError(PolicyError):
    """Raised when policy denies a tool call."""


class PolicyApprovalRequiredError(PolicyError):
    """Raised when policy requires approval before execution."""


class PolicyContextError(PolicyError):
    """Raised when trusted policy context cannot be constructed."""


class PolicyPersistenceError(DatabaseError):
    """Raised when policy persistence cannot complete transactionally."""


class PolicyAnalysisError(PolicyError):
    """Raised when static policy analysis cannot complete."""


class ApprovalError(SentinelForgeError):
    """Base exception for human approval gate failures."""


class ApprovalRequestNotFoundError(ApprovalError):
    """Raised when an approval request cannot be found."""


class ApprovalDecisionNotFoundError(ApprovalError):
    """Raised when an approval decision cannot be found."""


class ApprovalExecutionNotFoundError(ApprovalError):
    """Raised when an approval execution cannot be found."""


class ApprovalInvalidStateError(ApprovalError):
    """Raised when an approval lifecycle transition is invalid."""


class ApprovalExpiredError(ApprovalInvalidStateError):
    """Raised when an approval request has expired."""


class ApprovalRejectedError(ApprovalInvalidStateError):
    """Raised when a rejected approval request is used."""


class ApprovalCancelledError(ApprovalInvalidStateError):
    """Raised when a cancelled approval request is used."""


class ApprovalIntegrityError(ApprovalError):
    """Raised when a request fingerprint no longer matches approved content."""


class ApprovalReplayError(ApprovalError):
    """Raised when an approval is replayed or already consumed."""


class ApprovalAlreadyConsumedError(ApprovalReplayError):
    """Raised when a consumed approval is used again."""


class ApprovalPersistenceError(DatabaseError, ApprovalError):
    """Raised when approval persistence cannot complete transactionally."""


class ApprovalExecutionError(ApprovalError):
    """Raised when a resumed approval execution fails."""


class ApprovalCurrentPolicyDeniedError(ApprovalExecutionError):
    """Raised when current policy blocks an approved resume."""


class ApprovalSafetyBlockedError(ApprovalExecutionError):
    """Raised when current Gateway safety blocks an approved resume."""


class ReviewerIdentityError(ApprovalError):
    """Raised when a local reviewer or operator identity is invalid."""


class EvaluationError(SentinelForgeError):
    """Base exception for evidence-based evaluation failures."""


class EvaluationConfigurationError(EvaluationError):
    """Raised when evaluation configuration is unsafe or disabled."""


class EvaluationDatasetNotFoundError(EvaluationError):
    """Raised when an evaluation dataset cannot be found."""


class EvaluationDatasetValidationError(EvaluationError):
    """Raised when an evaluation dataset fails strict validation."""


class EvaluationSuiteNotFoundError(EvaluationError):
    """Raised when an evaluation suite cannot be found."""


class EvaluationSuiteValidationError(EvaluationError):
    """Raised when an evaluation suite fails strict validation."""


class EvaluationRunNotFoundError(EvaluationError):
    """Raised when an evaluation run cannot be found."""


class EvaluationCaseNotFoundError(EvaluationError):
    """Raised when an evaluation case result cannot be found."""


class EvaluationAssertionError(EvaluationError):
    """Raised when an assertion handler cannot evaluate safely."""


class EvaluationArtifactCollectionError(EvaluationError):
    """Raised when run artifacts cannot be collected safely."""


class EvaluationPersistenceError(DatabaseError, EvaluationError):
    """Raised when evaluation persistence cannot complete transactionally."""


class EvaluationReportError(EvaluationError):
    """Raised when an evaluation report cannot be generated or written."""


class BaselineError(EvaluationError):
    """Base exception for baseline governance failures."""


class BaselineNotFoundError(BaselineError):
    """Raised when a baseline cannot be found."""


class BaselineInvalidStateError(BaselineError):
    """Raised when a baseline state transition is invalid."""


class BaselineCreationRejectedError(BaselineError):
    """Raised when baseline creation is rejected by governance rules."""


class BaselinePersistenceError(EvaluationPersistenceError, BaselineError):
    """Raised when baseline persistence fails."""


class RegressionError(EvaluationError):
    """Base exception for regression comparison failures."""


class RegressionComparisonError(RegressionError):
    """Raised when regression comparison cannot complete."""


class RegressionPersistenceError(EvaluationPersistenceError, RegressionError):
    """Raised when regression persistence fails."""


class CriticalRegressionError(RegressionError):
    """Raised when a critical regression is detected."""


class ReleaseError(SentinelForgeError):
    """Base exception for release qualification failures."""


class ReleaseConfigurationError(ReleaseError):
    """Raised when release qualification is disabled or misconfigured."""


class BuildCandidateError(ReleaseError):
    """Base exception for build-candidate failures."""


class BuildCandidateInvalidError(BuildCandidateError):
    """Raised when a build candidate is invalid or fails verification."""


class BuildCandidateNotFoundError(BuildCandidateError):
    """Raised when a build candidate cannot be found."""


class BuildCandidatePersistenceError(DatabaseError, BuildCandidateError):
    """Raised when build-candidate persistence fails."""


class ReleaseProfileError(ReleaseError):
    """Base exception for release profile failures."""


class ReleaseProfileInvalidError(ReleaseProfileError):
    """Raised when a release profile fails strict validation."""


class ReleaseProfileNotFoundError(ReleaseProfileError):
    """Raised when a release profile cannot be found."""


class ReleaseProfilePersistenceError(DatabaseError, ReleaseProfileError):
    """Raised when release-profile persistence fails."""


class QualificationError(ReleaseError):
    """Base exception for release qualification run failures."""


class QualificationResourceNotFoundError(QualificationError):
    """Raised when a qualification-related resource cannot be found."""


class QualificationPersistenceError(DatabaseError, QualificationError):
    """Raised when release qualification persistence fails."""


class QualificationManifestIntegrityError(QualificationError):
    """Raised when a qualification manifest fails integrity verification."""


class QualificationReportError(QualificationError):
    """Raised when release reports cannot be generated or written."""


class QualificationComparisonError(QualificationError):
    """Raised when qualification comparison cannot complete."""


class OrchestrationError(SentinelForgeError):
    """Base exception for controlled multi-agent orchestration failures."""


class OrchestrationConfigurationError(OrchestrationError):
    """Raised when orchestration is disabled or misconfigured."""


class AgentProfileError(OrchestrationError):
    """Base exception for orchestration agent-profile failures."""


class AgentProfileInvalidError(AgentProfileError):
    """Raised when an agent profile fails strict validation."""


class AgentProfileNotFoundError(AgentProfileError):
    """Raised when an agent profile cannot be found."""


class AgentProfilePersistenceError(DatabaseError, AgentProfileError):
    """Raised when agent-profile persistence fails."""


class WorkflowError(OrchestrationError):
    """Base exception for orchestration workflow failures."""


class WorkflowInvalidError(WorkflowError):
    """Raised when a workflow definition fails strict validation."""


class WorkflowNotFoundError(WorkflowError):
    """Raised when a workflow definition cannot be found."""


class WorkflowPersistenceError(DatabaseError, WorkflowError):
    """Raised when workflow persistence fails."""


class WorkflowAnalysisError(WorkflowError):
    """Raised when static workflow analysis cannot complete."""


class OrchestrationRunNotFoundError(OrchestrationError):
    """Raised when an orchestration run cannot be found."""


class OrchestrationValidationError(OrchestrationError):
    """Raised when an orchestration request or run fails validation."""


class OrchestrationBlockedError(OrchestrationError):
    """Raised when orchestration is blocked on approval or policy state."""


class OrchestrationFailedError(OrchestrationError):
    """Raised when orchestration completes unsuccessfully."""


class OrchestrationCanceledError(OrchestrationError):
    """Raised when a canceled orchestration cannot proceed."""


class OrchestrationBudgetExceededError(OrchestrationError):
    """Raised when orchestration exceeds a configured budget."""


class OrchestrationIllegalStateTransitionError(OrchestrationError):
    """Raised when a run or task transition is not permitted."""


class OrchestrationIntegrityError(OrchestrationError):
    """Raised when orchestration hashes or immutable records do not verify."""


class OrchestrationPersistenceError(DatabaseError, OrchestrationError):
    """Raised when orchestration persistence cannot complete transactionally."""


class AgentTaskFailedError(OrchestrationError):
    """Raised when one orchestrated agent task fails."""


class AgentOutputValidationError(OrchestrationError):
    """Raised when an agent result violates its output contract."""
