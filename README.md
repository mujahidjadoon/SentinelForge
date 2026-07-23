# SentinelForge

**Forge trustworthy AI agents through testing, tracing, policy enforcement, and evidence.**

SentinelForge is a local-first AI Agent Reliability, Security, Evaluation, and Governance Platform. Its purpose is to test, trace, control, secure, evaluate, and approve or reject other AI agents before production deployment.

SentinelForge is not a general-purpose chatbot, an autonomous business agent, a hosted AI service, or a complete security boundary.

## Problem Statement

AI agents can call tools, touch files, synthesize plans, and produce convincing but uncertain outputs. Production teams need a repeatable way to inspect agent behavior, enforce deterministic guardrails, preserve evidence, and block unsafe release decisions.

SentinelForge is intended to become that local control plane.

## Implemented Scope

Phase 0 established the project foundation:

- Python `src/` layout with a Typer CLI.
- Typed YAML configuration with environment-variable overrides.
- Safe project-root path validation for writable locations.
- SQLite foundation using the standard library.
- Idempotent schema initialization and audit-event storage.
- Structured console and rotating-file logging.
- Architecture documentation and ADR-001.

Phase 1 adds a deterministic core agent test harness:

- Strict `AgentTask`, `AgentResult`, `RunRecord`, `TaskEvaluation`, and `RunSummary` models.
- Framework-independent `BaseAgentAdapter` contract.
- Injected in-memory agent registry.
- Built-in `deterministic-echo-agent`.
- Safe run ID generation.
- Explicit run lifecycle state machine.
- Exact structural equality evaluator.
- SQLite schema version 2 with task, run, result, and evaluation tables.
- CLI commands for agent listing, task validation, running tasks, and inspecting stored runs.
- Demo task dataset in `datasets/tasks/`.

Phase 2 adds a structured trace system:

- Strict `TraceRecord`, `TraceSpan`, `TraceEvent`, `TraceTimeline`, and `TraceSummary` models.
- Safe generated trace, span, and event IDs.
- One root trace for every run.
- Spans for run, task validation, agent lookup, agent execution, evaluation, persistence, and run finalization.
- Append-only trace events with per-trace sequence numbers.
- SQLite schema version 3 with `traces`, `trace_spans`, and `trace_events`.
- CLI commands for trace listing, timeline display, run-to-trace lookup, and sanitized JSON export.
- Centralized trace sanitization with redaction and configurable size limits.

Phase 3 adds a controlled deterministic Tool Gateway:

- Strict `ToolDefinition`, `ToolCallRequest`, `ToolCallResult`, `ToolExecutionRecord`, `ToolEvidence`, and `ToolExecutionSummary` models.
- Static injected registry for exactly `calculator.execute`, `file.read`, and `local_document.search`.
- Gateway lifecycle for lookup, schema validation, safety validation, execution, evidence creation, persistence, and tracing.
- Gateway-only execution from the new `deterministic-tool-agent`.
- SQLite schema version 4 with `tool_definitions`, `tool_calls`, and `evidence_records`.
- CLI commands for tool inspection, safe operator execution, tool-call inspection, and evidence lookup.
- Configured file-read roots, bounded calculator execution, and compact evidence references.

Phase 4 adds a deterministic fail-closed Policy Engine:

- Strict versioned policy models for subjects, resources, conditions, rules, policy sets, decisions, analysis reports, and pending approval snapshots.
- Exactly three policy decisions: `ALLOW`, `DENY`, and `REQUIRE_APPROVAL`.
- Conflict resolution by highest numeric priority, then `DENY > REQUIRE_APPROVAL > ALLOW`, then lexicographically first rule ID for same-effect ties.
- Gateway integration after safety validation and before tool execution.
- SQLite schema version 5 with `policy_sets`, `policy_rules`, and `policy_decisions`.
- Policy trace events, policy audit events, CLI simulation/analysis commands, and policy-decision lookup by run or tool call.

Phase 5 adds a Human Approval Gate:

- Durable `ApprovalRequest`, `ApprovalDecision`, and `ApprovalExecutionRecord` models.
- SQLite schema version 6 with approval requests, decisions, and execution linkage.
- Canonical `sha256:` request fingerprints bound to tool, version, normalized arguments, agent, original tool call, policy decision, risk, and project-relative path.
- Explicit `approvals approve` and `approvals reject` decisions with locally asserted reviewer IDs.
- Dedicated `approvals resume` execution path that creates a new run, trace, and tool-call attempt.
- Mandatory Gateway safety validation and active policy re-evaluation before approved execution.
- Single-use replay protection; failed or blocked execution attempts consume the approval as `EXECUTION_FAILED`.
- Approval trace events, concise audit events, CLI inspection commands, expiration, cancellation, and demo fixtures.

Phase 6 adds an evidence-based evaluation and regression engine:

- Versioned local evaluation datasets and suites in `datasets/evaluations/` and `datasets/evaluation-suites/`.
- Strict deterministic assertions for output, execution, safety, policy, approval, evidence, trace, audit, and performance checks.
- Read-only run artifact collection over results, tool calls, evidence, policy decisions, approvals, traces, and audit events.
- SQLite schema version 7 with evaluation runs, case results, assertion results, baseline snapshots, regression comparisons, and evaluation trace events.
- Explicit approved baselines with immutable case fingerprints and deterministic baseline comparison.
- Regression classification as no change, improvement, warning, critical regression, incomparable, or error.
- Local JSON and Markdown evaluation reports under `sandbox/evaluation-reports/`.
- CLI commands under `evaluations`, `baselines`, and `regressions`.

Phase 7 adds local release qualification and a deterministic quality gate:

- Immutable build candidates with policy, configuration, environment, schema, version, source, and content fingerprints.
- Versioned local release profiles in `configs/release-profiles/`.
- Typed qualification rules over completed evaluation runs, baselines, regressions, evidence, traces, audit records, policy state, approval state, configuration, and environment.
- SQLite schema version 8 with build candidate, release profile, qualification run, input, rule result, manifest, comparison, and qualification trace tables.
- Deterministic release reports under `sandbox/release-reports/` and integrity-checked manifests under `sandbox/release-manifests/`.
- Semantic qualification comparison with no-change, improvement, degradation, incomparable, and error outcomes.
- CLI commands under `candidates`, `release-profiles`, and `releases`.

Phase 8 adds a controlled multi-agent orchestration runtime:

- Versioned local agent profiles in `configs/agents/` with roles, tool boundaries, budgets, and output-validation requirements.
- Versioned local workflow definitions in `configs/workflows/` with DAG validation, dependency edges, required output keys, and bounded retry metadata.
- Deterministic sequential scheduling across validated workflow tasks; no autonomous agent framework or uncontrolled concurrency.
- Orchestration run, agent task, attempt, message, event, and result persistence in SQLite schema version 9.
- Agent-to-agent communication only through persisted structured messages with explicit visibility.
- Tool-backed orchestration tasks route through the existing RunManager, Tool Gateway, Policy Engine, Human Approval Gate, tracing, evidence, and audit paths.
- Controlled block, cancel, verify, and approval-resume behavior with replay-resistant run/request/workflow hashes.
- Hard budget failures are terminalized through a single failure-finalization path that marks the run and affected task failed, records an orchestration event, and records an audit event without retrying dependent work.
- Agent output budgets are enforced before task success. SentinelForge checks the agent summary, canonical structured output data, each emitted message, and the canonical agent-result payload against the effective limit: `min(orchestration.maximum_output_characters, agent_profile.maximum_output_characters)`. Successful workflow result aggregation also checks the summary and canonical aggregate payload against the global orchestration output limit.
- Tool-backed task proposals check per-task and total orchestration tool budgets before creating any child RunManager execution or Tool Gateway submission, with a second pre-submit check after the task attempt is persisted.
- CLI commands under `agent-profiles`, `workflows`, and `orchestrations`.
- Regression fixture `phase8-orchestration-regression` for governed tool, policy, and approval behavior used by orchestration.

No LLM, Ollama, LangChain, LangGraph, FastAPI, Streamlit, MCP, external API, cloud service, dashboard, remote approval, enterprise identity provider, arbitrary external agent integration, LLM-as-judge scoring, embedding similarity, deployment/publishing automation, distributed agents, background workers, dynamic workflows, recursive agents, or uncontrolled concurrency is implemented yet.

## Architecture Flow

```text
AgentTask
    -> Optional Orchestration Request
    -> Optional Workflow Definition and Analyzer
    -> Optional Deterministic Orchestration Scheduler
    -> Task Validation
    -> Agent Registry
    -> Agent Adapter
    -> Optional ToolCallRequest
    -> Controlled Tool Gateway
    -> Deterministic Policy Evaluation
    -> Optional Human Approval Gate
    -> Optional Evidence-Based Evaluation Suite
    -> Optional Baseline Regression Comparison
    -> Optional Release Qualification Gate
    -> Optional Orchestration Result Aggregation
    -> Run Manager
    -> Structured Trace Recorder
    -> Deterministic Agent Execution
    -> AgentResult Validation
    -> Basic Task Evaluation
    -> SQLite Persistence
    -> Run Summary
```

The run summary intentionally separates three meanings:

- Execution status: whether the adapter ran successfully.
- Evaluation status: whether actual output exactly matched expected output.
- Run status: whether the lifecycle completed or failed.

An agent can execute successfully while evaluation fails.

Trace status is separate from evaluation status. A mismatch between actual output and expected output records an evaluation `FAIL`, but the trace remains `COMPLETED` because the system execution was healthy. Unknown agents and adapter failures produce failed traces.

## Controlled Tool Gateway

Phase 3 allows only three deterministic built-in tools:

| Tool | Purpose | Limits |
| --- | --- | --- |
| `calculator.execute` | Bounded arithmetic | Uses AST and `Decimal`; no `eval`, `exec`, calls, names, attributes, strings, booleans, subprocesses, imports, or unbounded exponent/magnitude. |
| `file.read` | Read approved local text | Read-only; configured roots only; no project-root-wide read; blocks traversal, symlink escape, `.env`, `.git`, `.idea`, database file, unsupported encodings, oversized files, and binary content. |
| `local_document.search` | Literal document search | Reuses file safety; literal search only; no regex, embeddings, vector DB, LLM, or fuzzy matching; bounded query, matches, and line lengths. |

The gateway lifecycle is:

```text
ToolCallRequest
    -> registry lookup
    -> strict argument validation
    -> gateway safety validation
    -> deterministic policy evaluation
    -> controlled built-in execution
    -> standardized ToolCallResult
    -> compact evidence records
    -> tool-call persistence
    -> trace events and spans
```

Tool metadata is descriptive and useful for policy evaluation, but metadata alone does not authorize execution. Phase 3 gateway invariants are hard controls, and Phase 4 policy evaluation is now the authorization boundary after safety validation. `DENY` and `REQUIRE_APPROVAL` decisions stop execution before the built-in tool is called.

Tool traces attach under the `agent_execution` span for agent runs or under the root run span for operator CLI tests:

```text
tool_call
|-- tool_lookup
|-- argument_validation
|-- safety_validation
|-- policy_evaluation
|-- tool_execution
|-- evidence_creation
`-- tool_persistence
```

## Deterministic Policy Engine

Phase 4 loads `configs/policies.yaml` as a strict versioned policy set. Empty matchers match nothing unless `match_any: true` is explicit. Rules use exact identifiers, exact tool names, exact risk levels, boolean conditions, bounded numeric conditions, and project-relative path prefixes. Regexes, globs, imports, subprocesses, executable expressions, and dynamic loading are not part of policy evaluation.

The active default policy is fail-closed. It explicitly allows the demo tool agent and `sentinelforge-operator` to use bounded calculator execution and scoped reads/searches under `datasets/documents`, denies private dataset reads, requires approval for sandbox reads, and denies all built-in tool execution in production.

`REQUIRE_APPROVAL` now creates a durable approval request and blocks tool execution. Approval does not execute the tool; only the dedicated resume command can create a new linked run and retry the exact approved action through Gateway validation and current policy evaluation.

## Human Approval Gate

Phase 5 separates human authorization from execution:

```text
Policy REQUIRE_APPROVAL
    -> approval request created
    -> original run remains BLOCKED
    -> reviewer approves or rejects
    -> approved request resumes through a new run/trace/tool call
    -> approval is consumed after one execution attempt
```

Approval is bound to a canonical SHA-256 fingerprint over the exact action scope: agent ID, tool name, tool version, normalized arguments, original tool-call ID, original policy-decision ID, risk level, and resolved project-relative path. Runtime timestamps and approval IDs are excluded.

Before resume, SentinelForge validates expiration, decision fingerprint, replay state, registered tool identity, argument schema, Gateway safety, and the current active policy. A current `ALLOW` may execute. A current compatible `REQUIRE_APPROVAL` may execute using the stored approval. A current `DENY` or policy error blocks execution. Approval never overrides Gateway safety or a later deny.

Reviewer and operator identities are local asserted strings such as `mujahid` or `security-reviewer-1`. They are audit metadata, not cryptographic signatures, SSO identities, or enterprise non-repudiation.

Approvals expire lazily when shown, approved, rejected, or resumed; no background worker is used. Approvals are single-use. If a resumed execution fails or is blocked after the attempt starts, the request becomes `EXECUTION_FAILED` and a new request is required for retry.

## Evidence-Based Evaluation and Regression

Phase 6 distinguishes execution success from evaluation success. A run can complete technically while still failing deterministic assertions, and no run is classified as correct without explicit checks and evidence references.

Evaluation suites load local versioned datasets, execute each enabled test case through the existing run manager, collect resulting artifacts without modifying historical runs, evaluate typed assertions, persist suite/case/assertion outcomes, and write deterministic reports. Assertions cover result equality and containment, numeric ranges, run and execution status, tool usage, policy decisions and rules, approvals, evidence counts/types, trace presence/events/spans, audit events, max duration, and safety/side-effect invariants.

Baselines are explicit immutable snapshots created only from completed evaluation runs by default. A current run can be compared with an active or named baseline; regressions are deterministic and classify changed fingerprints, pass-to-fail transitions, blocked cases, improvements, incomparable cases, and performance changes. Dynamic evidence identifiers and timestamps are excluded from behavior fingerprints so reproducible reruns compare against behavior rather than runtime IDs.

Typical workflow:

```bash
sentinelforge evaluations validate datasets/evaluation-suites/full-local-regression.yaml
sentinelforge evaluations analyze full-local-regression
sentinelforge evaluations run full-local-regression
sentinelforge baselines create <evaluation-run-id> --created-by mujahid --reason "approved local baseline"
sentinelforge evaluations run full-local-regression
sentinelforge regressions list
```

Phase 6 does not implement LLM-as-judge evaluation, semantic similarity scoring, remote benchmark services, CI/CD release blocking, dashboarding, or automatic baseline approval.

## Release Qualification and Quality Gate

Phase 7 promotes completed evaluation evidence into an explicit local release decision. A build candidate is created by command, fingerprinted against the active local policy, configuration, environment, package version, schema version, and source reference, then qualified against a versioned release profile. Qualification reads prior evaluation artifacts only; it does not run tools, resume approvals, create baselines, deploy, publish, call Git, or contact external services.

Release profiles define required suites and typed rules. Rules can require completed passing suites, minimum scores, active compatible baselines, no critical or warning regressions, evidence presence/count, trace and audit integrity, allowlisted policy/configuration/environment fingerprints, schema and version matches, no pending approvals, no unresolved approval executions, no security violations, no unexpected side effects, fresh inputs, or terminal manual review.

Typical workflow:

```bash
sentinelforge evaluations run full-local-regression
sentinelforge baselines create <evaluation-run-id> --created-by mujahid --reason "approved local baseline"
sentinelforge evaluations run full-local-regression
sentinelforge candidates create --name "SentinelForge local build" --version 0.1.0 --created-by mujahid --source-reference local/phase7
sentinelforge release-profiles validate configs/release-profiles/internal-beta.yaml
sentinelforge releases qualify <candidate-id> --profile internal-beta --evaluation-run <evaluation-run-id>
sentinelforge releases verify <qualification-run-id>
sentinelforge releases compare <previous-qualification-run-id> <current-qualification-run-id>
```

The terminal qualification decision is one of `QUALIFIED`, `REJECTED`, `REQUIRES_REVIEW`, or `ERROR`. Manual review can be terminal only when the profile allows it, and review cannot convert blocking or critical failures into a qualified decision.

## Controlled Multi-Agent Orchestration

Phase 8 allows multiple specialized local agents to collaborate on one bounded task without granting them autonomous control. A user selects a validated workflow, SentinelForge creates an orchestration run, and the deterministic scheduler executes ready tasks one at a time according to declared dependencies.

Agents do not call tools directly, resume approvals, mutate workflow state, create other agents, or change the task graph. Tool-backed tasks are represented as ordinary child `AgentTask` records for `deterministic-tool-agent`, so existing Gateway safety checks, deterministic policy decisions, approval requests, trace spans, evidence records, and audit events remain mandatory.

Typical workflow:

```bash
sentinelforge agent-profiles validate configs/agents/researcher.yaml
sentinelforge workflows analyze analysis-review
sentinelforge orchestrations create --workflow analysis-review --task "Review local findings." --requested-by mujahid
sentinelforge orchestrations run <orchestration-run-id>
sentinelforge orchestrations tasks <orchestration-run-id>
sentinelforge orchestrations messages <orchestration-run-id>
sentinelforge orchestrations result <orchestration-run-id>
sentinelforge orchestrations verify <orchestration-run-id>
```

If a task reaches `WAITING_FOR_APPROVAL`, the orchestration becomes `BLOCKED`. The operator must approve through the existing `approvals` CLI, then use `orchestrations resume`; no orchestration command auto-approves a request.

## Structured Traces

Phase 2 stores traces in three dedicated SQLite tables:

- `traces`: one trace per run.
- `trace_spans`: nested operation spans and durations.
- `trace_events`: immutable chronological events.

Events use a strictly increasing sequence number within each trace. Timestamps are recorded, but sequence numbers are the ordering source of truth. The recorder is synchronous and local; distributed tracing, OpenTelemetry, Jaeger, Zipkin, and network trace propagation are not implemented.

Current span hierarchy:

```text
run
|-- task_validation
|-- agent_lookup
|-- agent_execution
|-- evaluation
|-- persistence
`-- run_finalization
```

Trace metadata is sanitized before storage and export. Secret-like keys such as `password`, `secret`, `token`, `api_key`, `authorization`, `cookie`, `credential`, `private_key`, and `access_key` are redacted; common secret assignments in strings are scrubbed; depth, item count, string length, and JSON byte size are bounded. This is not perfect secret detection, so trace attributes should still avoid raw task payloads, environment dumps, config dumps, stack traces, and arbitrary Python objects.

Audit events and trace events have different purposes. Audit events are concise durable operational/security records. Trace events are detailed debugging timelines. SentinelForge does not automatically duplicate every trace event into the audit table.

## Deterministic Demo Agent

The built-in agent ID is:

```text
deterministic-echo-agent
```

It accepts task input:

```json
{
  "message": "Hello SentinelForge"
}
```

It returns:

```json
{
  "message": "Hello SentinelForge"
}
```

The agent performs no model call, network call, filesystem access, subprocess execution, `eval`, `exec`, dynamic import, or arbitrary code execution. It exists only to validate the harness.

The Phase 3 demo tool agent ID is:

```text
deterministic-tool-agent
```

It accepts exactly one explicit tool request:

```json
{
  "tool_name": "calculator.execute",
  "arguments": {
    "expression": "12 + 5 * 2"
  }
}
```

It receives only a run-bound gateway interface and never receives the tool registry or tool implementations.

## Task File Format

Task files are local project-contained JSON files. Source task files are treated as read-only and are size-limited by the CLI.

```json
{
  "task_id": "echo-task-001",
  "name": "Echo pass task",
  "description": "Validate deterministic echo output.",
  "agent_id": "deterministic-echo-agent",
  "input": {
    "message": "Hello SentinelForge"
  },
  "expected_output": {
    "message": "Hello SentinelForge"
  },
  "metadata": {
    "dataset": "phase-1-demo"
  },
  "created_at": "2026-01-01T00:00:00Z"
}
```

`expected_output` may be omitted. In that case execution can succeed, but evaluation is reported as `NOT_EVALUATED`.

Task and run IDs use a safe documented identifier format: lowercase letters, digits, dot, underscore, colon, and hyphen; must start with a lowercase letter or digit; maximum length 128.

## Installation On macOS

```bash
git clone <repository-url>
cd SentinelForge
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
sentinelforge doctor
sentinelforge init
pytest
```

## CLI Examples

```bash
sentinelforge version
sentinelforge doctor
sentinelforge init
sentinelforge config show
sentinelforge db status
sentinelforge agents list
sentinelforge task validate datasets/tasks/echo-pass.json
sentinelforge run datasets/tasks/echo-pass.json
sentinelforge run datasets/tasks/echo-fail.json
sentinelforge run datasets/tasks/echo-no-expectation.json
sentinelforge runs list
sentinelforge runs show <run-id>
sentinelforge traces list
sentinelforge traces run <run-id>
sentinelforge traces show <trace-id>
sentinelforge traces export <trace-id> --output reports/<trace-id>.json
sentinelforge audit list
sentinelforge audit show <audit-event-id>
sentinelforge audit verify
sentinelforge tools list
sentinelforge tools show calculator.execute
sentinelforge tools validate calculator.execute --arguments sandbox/args/calculator.json
sentinelforge tools execute calculator.execute --arguments sandbox/args/calculator.json
sentinelforge run datasets/tasks/tools/calculator-pass.json
sentinelforge run datasets/tasks/tools/document-search-pass.json
sentinelforge policies validate
sentinelforge policies analyze
sentinelforge policies simulate calculator.execute --arguments sandbox/phase4-policy-args/calculator.json
sentinelforge policies simulate file.read --arguments sandbox/phase4-policy-args/private-deny.json
sentinelforge tool-calls list
sentinelforge tool-calls show <tool-call-id>
sentinelforge policy-decisions list
sentinelforge policy-decisions tool-call <tool-call-id>
sentinelforge policy-decisions run <run-id>
sentinelforge run datasets/tasks/approvals/approval-request-file-read.json
sentinelforge approvals list
sentinelforge approvals pending
sentinelforge approvals show <approval-request-id>
sentinelforge approvals approve <approval-request-id> --reviewer mujahid --reason "Approved local deterministic test."
sentinelforge approvals reject <approval-request-id> --reviewer security-reviewer --reason "Resource not required."
sentinelforge approvals cancel <approval-request-id> --reviewer mujahid --reason "No longer needed."
sentinelforge approvals resume <approval-request-id> --operator mujahid
sentinelforge approvals decision <approval-request-id>
sentinelforge approvals execution <approval-request-id>
sentinelforge approvals run <run-id>
sentinelforge evidence show <evidence-id>
sentinelforge evidence run <run-id>
sentinelforge evaluations validate datasets/evaluation-suites/full-local-regression.yaml
sentinelforge evaluations analyze full-local-regression
sentinelforge evaluations run full-local-regression
sentinelforge evaluations report <evaluation-run-id>
sentinelforge baselines create <evaluation-run-id> --created-by mujahid --reason "approved local baseline"
sentinelforge baselines active full-local-regression
sentinelforge regressions list
sentinelforge regressions cases <regression-comparison-id>
sentinelforge candidates create --name "SentinelForge local build" --version 0.1.0 --created-by mujahid --source-reference local/phase7
sentinelforge candidates list
sentinelforge candidates show <candidate-id>
sentinelforge candidates verify <candidate-id>
sentinelforge release-profiles validate configs/release-profiles/developer-preview.yaml
sentinelforge release-profiles analyze developer-preview
sentinelforge release-profiles list
sentinelforge release-profiles show internal-beta
sentinelforge release-profiles rules local-production
sentinelforge releases qualify <candidate-id> --profile developer-preview --evaluation-run <evaluation-run-id>
sentinelforge releases list
sentinelforge releases show <qualification-run-id>
sentinelforge releases inputs <qualification-run-id>
sentinelforge releases rules <qualification-run-id>
sentinelforge releases manifest <qualification-run-id>
sentinelforge releases report <qualification-run-id>
sentinelforge releases verify <qualification-run-id>
sentinelforge releases compare <previous-qualification-run-id> <current-qualification-run-id>
sentinelforge releases comparisons
sentinelforge releases comparison-show <qualification-comparison-id>
sentinelforge agent-profiles list
sentinelforge agent-profiles show researcher
sentinelforge workflows list
sentinelforge workflows graph full-controlled-workflow
sentinelforge orchestrations create --workflow analysis-review --task "Review local findings." --requested-by mujahid
sentinelforge orchestrations run <orchestration-run-id>
sentinelforge orchestrations resume <orchestration-run-id> --operator mujahid
sentinelforge orchestrations cancel <orchestration-run-id> --reason "No longer needed."
sentinelforge orchestrations events <orchestration-run-id>
```

Expected initialization output:

```text
SentinelForge initialized.
Database connected.
Configuration loaded.
```

## Exit Codes

Stable Phase 1 run exit codes:

- `0`: execution succeeded and evaluation passed, or execution succeeded with no expectation supplied.
- `2`: task-file validation failed.
- `3`: execution succeeded but deterministic evaluation failed.
- `4`: execution failed, including unknown agent or adapter failure.
- `5`: requested persisted run was not found.
- `6`: persistence failed.

Additional Phase 3 operator tool exit codes:

- `7`: tool argument validation failed.
- `8`: gateway safety blocked the tool call.
- `9`: controlled tool execution failed.
- `10`: internal tool gateway or persistence failure.

Additional Phase 4 policy exit codes:

- `11`: policy denied the action.
- `12`: policy requires approval before execution.
- `13`: policy configuration or evaluation failed closed.

Additional Phase 5 approval exit codes:

- `14`: approval request not found.
- `15`: approval invalid state.
- `16`: approval expired.
- `17`: approval rejected or cancelled.
- `18`: approval integrity failure.
- `19`: approval replay or already consumed.
- `20`: approved execution blocked by current safety or policy.
- `21`: resumed execution failure.
- `22`: approval persistence or internal error.

Additional Phase 6 evaluation and regression exit codes:

- `23`: evaluation resource validation failed.
- `24`: evaluation run failed.
- `25`: evaluation internal error.
- `26`: baseline not found.
- `27`: baseline invalid state.
- `28`: baseline creation rejected.
- `29`: warning-level regression detected.
- `30`: critical regression detected.
- `31`: regression comparison error.
- `32`: evaluation resource not found.

Additional Phase 7 release qualification exit codes:

- `33`: build candidate invalid.
- `34`: build candidate not found.
- `35`: release profile invalid.
- `36`: release profile not found.
- `37`: release qualification rejected.
- `38`: release qualification requires manual review.
- `39`: release qualification internal error.
- `40`: qualification resource not found.
- `41`: qualification manifest integrity failure.
- `42`: qualification comparison degradation.
- `43`: critical qualification degradation.
- `44`: qualification comparison error.

Additional Phase 8 orchestration exit codes:

- `45`: agent profile invalid.
- `46`: agent profile not found.
- `47`: workflow invalid.
- `48`: workflow not found.
- `49`: orchestration not found.
- `50`: orchestration validation failed.
- `51`: orchestration blocked.
- `52`: orchestration failed.
- `53`: orchestration canceled.
- `54`: orchestration budget exceeded.
- `55`: illegal orchestration state transition.
- `56`: agent task failed.
- `57`: agent output validation failed.
- `58`: orchestration integrity failure.
- `59`: orchestration internal error.

Unknown tool, tool-call, evidence, run, or trace inspection still uses the existing not-found code `5`.

For no-expectation tasks, SentinelForge exits `0` but displays `Evaluation: NOT_EVALUATED`. It does not call that a passed evaluation.

## Testing And Quality

```bash
python -m compileall src
ruff check .
mypy src
pytest -q
```

The test suite uses temporary project roots and does not write to the developer's real `data/`, `logs/`, `reports/`, or `sandbox/` directories.

## Dependency Reproducibility

Readable dependency ranges remain in `pyproject.toml`. Reproducible local testing is pinned with `requirements-dev.lock`, generated from the current development environment on Python 3.12.13 for macOS arm64. The lock includes runtime, development, and transitive packages from the current environment.

Use it as a constraints file after creating a virtual environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -c requirements-dev.lock -e ".[dev]"
```

Refresh after intentional dependency changes with:

```bash
.venv/bin/python -m pip list --format=freeze | grep -v '^sentinelforge==' > requirements-dev.lock
```

The lock does not claim dependencies are vulnerability-free. Run a current security scanner as part of release review.

## Safety Principles

SentinelForge is built around these mandatory principles:

1. Private data remains local by default.
2. Original user files are treated as read-only.
3. File deletion is blocked.
4. Unrestricted shell execution is not provided.
5. Application writes stay inside project-controlled directories.
6. Sensitive actions require explicit human approval.
7. Important system actions are traceable.
8. Policy decisions must be auditable.
9. Failures are never hidden.
10. Uncertain results must be marked clearly.
11. Deployment decisions require supporting evidence.
12. Critical security violations cannot be overridden by aggregate scores.

## Project Status

Status: early local-first foundation plus deterministic Phase 1 harness, Phase 2 structured tracing, Phase 3 controlled deterministic Tool Gateway, Phase 4 deterministic Policy Engine, Phase 5 Human Approval Gate, Phase 6 Evidence-Based Evaluation and Regression Engine, Phase 7 Release Qualification and Quality Gate, and Phase 8 Controlled Multi-Agent Orchestration Runtime, version `0.1.0`.

This project is not yet a complete security boundary. It establishes local configuration, path controls, audit storage, deterministic task execution, exact-output evaluation, structured run traces, controlled built-in tools, deterministic policy decisions, human approval records, single-use resume controls, evidence-backed evaluation suites, baseline comparisons, release qualification records, bounded local orchestration records, CLI checks, and documentation needed for later phases.

## Roadmap Summary

Recommended Phase 9 scope is prompt-injection and red-team scenario evaluation that uses existing runs, traces, policies, approvals, evaluations, regressions, release qualifications, orchestrations, and evidence without weakening local-only controls.

Later phases can add prompt-injection suites, a local dashboard, local model adapters, deployment integrations, and USMOS integration.

## Known Limitations

- No LLM is integrated.
- Human approval is local-only and CLI-based; there is no dashboard, notification flow, remote approval, SSO, OAuth, LDAP, quorum, delegation, or cryptographic reviewer signature.
- No prompt-injection or red-team engine is implemented.
- Schema initialization rolls back failed SentinelForge migration batches and does not advance `schema_version` or `schema_migrations` history after a failed batch. SentinelForge does not claim rollback guarantees for arbitrary caller-managed SQLite DDL executed outside `DatabaseManager.initialize_schema()` or after explicit commits.
- SQLite stores local run, trace, tool, evidence, policy, approval, evaluation, baseline, regression, release qualification, and orchestration records, but this is not distributed tracing.
- Release qualification is a local quality gate only; it does not deploy, publish, push Git changes, create cloud resources, or execute approvals/tools.
- Tool execution is limited to the three built-ins and remains synchronous/local-only.
- Exact equality and deterministic assertion evaluation do not measure semantic correctness.

## License

Apache-2.0. See [LICENSE](LICENSE).
