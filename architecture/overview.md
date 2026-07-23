# SentinelForge Architecture Overview

## Purpose

SentinelForge is a local-first AI Agent Reliability, Security, Evaluation, and Governance Platform. Its purpose is to test, trace, control, secure, evaluate, and approve or reject other AI agents before production deployment.

## Non-Goals

SentinelForge is not a general-purpose chatbot, autonomous business agent, hosted SaaS service, or cloud inference gateway. Phase 8 does not call an LLM, judge answers semantically, use embeddings, send approval notifications, verify enterprise identity, call remote benchmark services, show a dashboard, deploy releases, publish artifacts outside the local project, create distributed workers, or allow agents to bypass Gateway, policy, approval, trace, evidence, audit, or budget controls.

## Local-First Principles

Private data remains local by default. The foundation avoids network calls, telemetry, paid APIs, and cloud dependencies. Configuration is loaded from local YAML files and environment variables. SQLite stores local audit history in `data/sentinelforge.db`.

Application writes are restricted to approved project-controlled directories:

- `data/`
- `logs/`
- `sandbox/`
- `reports/`

Original user files are treated as read-only. File deletion and unrestricted shell execution are not implemented.

## Current Phase 8 Flow

Phase 8 keeps the deterministic core agent test harness, records a structured trace for every run, routes deterministic tool requests through the controlled Tool Gateway, evaluates deterministic policy before any built-in tool executes, creates durable human approval requests for `REQUIRE_APPROVAL` decisions, can run evidence-backed evaluation suites, can qualify explicit build candidates, and can execute a validated local multi-agent workflow through a deterministic scheduler:

```text
Orchestration Request
    -> Workflow Definition
    -> Workflow Analyzer
    -> Orchestration Run
    -> Deterministic Scheduler
    -> Agent Task
    -> Versioned Dataset Loader
    -> AgentTask
    -> Task Validation
    -> Root Trace Started
    -> Agent Registry
    -> Agent Adapter
    -> Optional ToolCallRequest
    -> Tool Gateway
    -> Policy Engine
    -> Optional Human Approval Gate
    -> ToolCallResult and Evidence
    -> Run Manager
    -> Deterministic Agent Execution
    -> AgentResult Validation
    -> Basic Task Evaluation
    -> SQLite Persistence
    -> Run Finalization
    -> Root Trace Completed or Failed
    -> Run Summary and Evidence
    -> Assertion Engine
    -> Evaluation Case Result
    -> Evaluation Run Result
    -> Optional Baseline Comparison
    -> Local Report
    -> Build Candidate
    -> Release Profile
    -> Release Qualification Rules
    -> Qualification Manifest and Report
    -> Optional Qualification Comparison
    -> Orchestration Result Aggregation
```

The run summary separates agent execution success, deterministic evaluation success, and lifecycle completion. The trace status separately reflects system execution health. Tool failures make the agent execution fail, while evaluation mismatches after successful tool execution keep the trace completed. A policy `REQUIRE_APPROVAL` decision creates an approval request and blocks the original run with `RunStatus.BLOCKED`; `DENY` fails closed without executing the tool.

The evaluation layer reads historical run artifacts but does not rewrite them. The release qualification layer reads completed evaluation, baseline, regression, evidence, trace, audit, policy, approval, configuration, and environment records without executing tools or approvals. The orchestration layer creates new bounded workflow runs and may create child tool runs, but only through the existing RunManager, Tool Gateway, Policy Engine, Human Approval Gate, tracing, evidence, and audit services.

## Structured Tracing

SQLite schema version 3 adds:

- `traces`: one trace per run.
- `trace_spans`: operation spans with parent relationships and durations.
- `trace_events`: append-only chronological events with per-trace sequence numbers.

The Phase 2 span hierarchy is:

```text
run
|-- task_validation
|-- agent_lookup
|-- agent_execution
|-- evaluation
|-- persistence
`-- run_finalization
```

Trace events are ordered by per-trace sequence number instead of relying on timestamps alone. The recorder is synchronous and local; distributed concurrency and OpenTelemetry are intentionally outside the current scope.

Trace metadata is sanitized centrally. Secret-like keys are redacted, common secret assignments in strings are scrubbed, and attribute depth, item count, string length, and serialized JSON bytes are bounded. This is a defensive control, not a guarantee of perfect secret detection.

Audit events and trace events are separate. Audit events remain concise durable operational/security records. Trace events provide detailed run timelines and are not automatically copied into audit storage.

## Controlled Tool Gateway

SQLite schema version 4 adds:

- `tool_definitions`: current built-in metadata.
- `tool_calls`: one final record per tool request.
- `evidence_records`: compact evidence references linked to runs, traces, and tool calls.

The gateway resolves tools from a static injected registry, validates arguments with strict Pydantic models, applies gateway safety checks, executes only approved built-ins, persists a standardized result, creates compact evidence references, and records trace spans/events. It does not dynamically import, shell out, call the network, write files, delete files, or load plugins.

Initial built-ins are exactly `calculator.execute`, `file.read`, and `local_document.search`. The calculator uses bounded AST parsing rather than `eval` or `exec`. File reads are restricted to configured roots, defaulting to `datasets/` and `sandbox/`, with traversal, symlink escape, sensitive names, oversized files, unsupported encodings, and binary content blocked. Document search is literal, bounded, and reuses the same file safety foundation.

Tool metadata is not a security boundary by itself. It describes deterministic/read-only/risk properties for traceability and Phase 4 policy evaluation; authorization now requires registry membership, gateway invariants, and an `ALLOW` policy decision.

## Deterministic Policy Engine

SQLite schema version 5 adds:

- `policy_sets`: immutable loaded policy-set snapshots by ID and version.
- `policy_rules`: normalized stored rule snapshots.
- `policy_decisions`: immutable decisions linked to runs, traces, and tool calls.

Phase 4 loads `configs/policies.yaml` and evaluates it synchronously after gateway safety validation and before tool execution. The only decisions are `ALLOW`, `DENY`, and `REQUIRE_APPROVAL`. `DENY` and `REQUIRE_APPROVAL` stop execution before the built-in tool is called. In Phase 5, approval-required decisions create durable approval requests; approval decisions and controlled resume executions are separate records.

Rules use exact agent IDs/prefixes, exact tool names, exact risk levels, read-only flags, project-relative path prefixes, environment selectors, required argument keys, bounded byte/match conditions, case sensitivity, and operator-initiated flags. Empty subject or resource matchers match nothing unless `match_any: true` is explicit. Policies do not use regexes, globs, imports, subprocesses, executable expressions, network calls, dynamic loading, or Python callbacks.

Conflict resolution is deterministic:

1. Highest numeric priority wins.
2. Equal priority uses `DENY > REQUIRE_APPROVAL > ALLOW`.
3. Same effect ties select the lexicographically first rule ID.

Policy evaluation creates policy trace spans/events and audit events. The active policy is fail-closed: missing, invalid, disabled, or failing policy configuration produces a `DENY` decision with evaluation status `ERROR`.

## Human Approval Gate

SQLite schema version 6 adds:

- `approval_requests`: immutable approved-action snapshots and lifecycle status.
- `approval_decisions`: one local reviewer approve/reject decision per request.
- `approval_executions`: one resumed execution attempt per approval request.

Approval and execution are separate. `approvals approve` records human authorization and never invokes a tool. `approvals resume` is the only path that consumes an approved request. Resume reconstructs the original normalized arguments from the approval snapshot and rejects replacement tools or arguments.

The approval fingerprint is canonical JSON hashed as `sha256:<hex>`. It binds tool name, tool version, normalized arguments, agent ID, original tool-call ID, original policy-decision ID, risk level, and resolved project-relative path. Runtime timestamps and approval IDs are excluded so the same request scope has a stable fingerprint.

Resume creates a new run, new trace, and new tool-call attempt linked through `approval_executions`. The original blocked run remains `RunStatus.BLOCKED`; it is never rewritten as completed after approval. The resumed path reuses the Tool Gateway, so argument validation, Gateway safety, policy evaluation, output validation, evidence persistence, and tracing all run again.

Current policy is re-evaluated at resume time. A current `ALLOW` can proceed. A current compatible `REQUIRE_APPROVAL` can proceed using the stored approval when tool identity, version, risk, normalized arguments, and fingerprint still match. A current `DENY` or policy evaluation error blocks execution. Approval never overrides Gateway safety or a later deny.

Approvals are single-use. If a resumed execution succeeds, status becomes `CONSUMED`. If an execution attempt starts and fails or is blocked, status becomes `EXECUTION_FAILED`; retry requires a new approval request. Expiration is checked lazily during show, decision, and resume operations. Reviewer IDs are local asserted identifiers, not SSO identities or cryptographic signatures.

## Evidence-Based Evaluation and Regression

SQLite schema version 7 adds:

- `evaluation_suites`: loaded suite metadata and content hashes.
- `evaluation_runs`: suite-level evaluation outcomes and fingerprints.
- `evaluation_case_results`: per-case result, child run, trace, score, and behavior fingerprint.
- `evaluation_assertion_results`: one persisted deterministic assertion result.
- `baseline_snapshots`: explicit immutable approved suite snapshots.
- `regression_comparisons`: suite-vs-baseline comparison summaries.
- `regression_case_comparisons`: per-case regression classifications.
- `evaluation_trace_events`: evaluation-run lifecycle events separate from child run traces.

Evaluation datasets are local YAML or JSON files. Each test case declares an agent task and typed assertions. Suites reference one or more datasets and enforce case/assertion limits from configuration.

The assertion engine is deterministic and typed. It supports run status, execution status, full or field-level result checks, substring/list/object containment, numeric ranges, coarse error codes, tool called/not-called checks, tool-call counts, policy decisions and winning rules, approval creation/status/absence, evidence existence/count/type, trace existence/status/span/event checks, audit-event checks, max duration, security invariant checks, and unexpected-side-effect checks.

Baselines are created explicitly from completed evaluation runs. They store compact case snapshots with behavior fingerprints, assertion fingerprints, policy outcomes, tool summaries, evidence summaries, and duration. A regression comparison classifies each current case against the baseline as no change, improvement, regression, incomparable, or error, with severity none, info, warning, or critical. Dynamic IDs and timestamps are retained as evidence but excluded from behavior fingerprints. Performance comparison uses the configured percentage threshold plus a small absolute noise floor so millisecond jitter does not become a behavioral regression.

The CLI exposes:

- `evaluations datasets`, `validate`, `analyze`, `suites`, `suite-show`, `run`, `list`, `show`, `cases`, `case`, `assertions`, and `report`.
- `baselines list`, `show`, `active`, `create`, and `invalidate`.
- `regressions compare`, `list`, `show`, and `cases`.

Phase 6 remains local-only and synchronous. It does not implement LLM-as-judge, semantic metrics, distributed execution, automatic baseline approval, dashboarding, or CI/CD release blocking.

## Release Qualification and Quality Gate

SQLite schema version 8 adds:

- `build_candidates`: immutable local candidate snapshots with policy, configuration, environment, schema, version, source, and content fingerprints.
- `release_profiles`: versioned local release profile snapshots.
- `release_profile_rules`: typed deterministic rule definitions in evaluation order.
- `release_qualification_runs`: terminal qualification decisions and content hashes.
- `release_qualification_inputs`: compact hashes and summaries of every input source used by a qualification.
- `release_qualification_rule_results`: deterministic rule outcomes and fingerprints.
- `release_qualification_manifests`: integrity records for completed qualifications.
- `release_qualification_comparisons`: semantic comparison of two completed qualification runs.
- `release_qualification_trace_events`: qualification-specific lifecycle events.

Build candidates are created explicitly. Candidate creation loads the active local policy and fingerprints the candidate against SentinelForge version, database schema version, policy ID/version/hash, configuration fingerprint, environment fingerprint, source reference, creator, and metadata. Candidate status is lifecycle metadata and is excluded from the immutable candidate content hash.

Release profiles are local YAML or JSON files under `configs/release-profiles/`. The loader rejects path traversal, files outside the configured profile root, unsupported extensions, unknown rule parameters, duplicate rules, secret-like metadata, unsafe identifiers, and same-version content drift in persistence. The built-in profiles are `developer-preview`, `internal-beta`, and `local-production`.

Qualification requires explicit completed evaluation run IDs by default. The collector reads evaluation runs and cases, active and referenced baselines, regression comparisons, evaluation trace events, persisted policy sets and decisions, pending approvals, unresolved approval executions, evidence records, run traces, trace events, audit events, and configuration/environment summaries. It records compact input hashes rather than copying all evidence payloads into the release report.

The rule engine is typed and deterministic. Rules can require suite presence/pass status, minimum scores, zero failed/error/blocked cases, active compatible baselines, no warning or critical regressions, maximum regressed or incomparable cases, required assertion types or test cases, evidence presence/count, trace and audit integrity, allowlisted policy/configuration/environment fingerprints, schema and version equality, no pending approvals, no unresolved approval executions, no security violations, no unexpected side effects, maximum evidence age, and explicit manual review.

Decision aggregation is conservative: input errors and rule errors become `ERROR` when the profile is fail-closed; failed blocking or critical rules reject; nonblocking failures reject; review results become `REQUIRES_REVIEW` only when the profile permits manual review; otherwise the decision is `QUALIFIED`. Manual review is terminal and cannot convert blocking or critical failures into a qualified release.

Qualification writes a local JSON/Markdown report and an integrity-checked manifest. Manifest verification recomputes the stored payload hash and the file payload hash. Qualification comparison classifies completed runs as no change, improvement, degradation, incomparable, or error, and critical degradations receive a dedicated exit code.

Phase 7 is a local quality gate, not deployment automation. It does not execute tools, resume approvals, run new evaluation suites, create baselines, mutate Git state, call cloud services, publish artifacts, or make remote CI/CD changes.

## Controlled Multi-Agent Orchestration

SQLite schema version 9 adds:

- `agent_profiles`: versioned local role and capability profiles.
- `workflow_definitions`: versioned local workflow snapshots.
- `workflow_tasks`: normalized declared workflow tasks.
- `workflow_edges`: normalized DAG dependencies.
- `orchestration_runs`: request, workflow hash, state, outcome, and aggregate counters.
- `orchestration_agent_tasks`: per-run workflow task state.
- `agent_task_attempts`: bounded attempt records.
- `agent_messages`: structured persisted task messages with visibility.
- `orchestration_events`: append-only orchestration lifecycle events.
- `orchestration_results`: terminal workflow aggregation records.

Agent profiles live under `configs/agents/`. They define role, status, instructions, allowed capabilities, allowed and denied tool names, maximum attempts, maximum tool calls, context and output limits, and output validation requirements. Workflow definitions live under `configs/workflows/`. They define a static DAG, entry task, dependency edge types, required output keys, retry bounds, tool bounds, and failure policy metadata.

The workflow analyzer loads profiles and workflows without execution. It rejects invalid resources through the strict loader and reports deterministic findings for permission expansion, dangling edges, missing contracts, skippable required tasks, and suspicious role/tool combinations.

The scheduler is intentionally sequential in Phase 8. It selects the next ready task by topological level, declared task order, then task ID. It never creates dynamic tasks, runs tasks concurrently, spawns recursive agents, or asks an agent to govern the workflow. If dependencies cannot be satisfied, the run fails closed as a deadlock.

Agent-to-agent communication is persisted as `agent_messages`. Messages have source, target, type, visibility, sequence number, evidence references, and a content hash. Task context is rebuilt from bounded request, workflow, dependency, and visible-message data; there is no shared mutable memory outside persisted orchestration state.

Tool-backed tasks are converted into child `AgentTask` records for `deterministic-tool-agent` and executed through the existing RunManager. Every tool request still passes through registry lookup, strict argument validation, Gateway safety validation, deterministic policy evaluation, optional approval request creation, evidence recording, persistence, trace spans/events, and audit records. Agents may propose tool-backed work, but SentinelForge owns the execution boundary.

Orchestration supports explicit create, run, cancel, verify, and controlled resume. A `REQUIRE_APPROVAL` child run makes the orchestration `BLOCKED` and stores the approval request ID on the waiting task. Approval must be handled through the existing approval service; `orchestrations resume` validates the blocked state and consumes the approved action through the dedicated approval resume coordinator before continuing the scheduler.

Phase 8 exposes CLI commands under `agent-profiles`, `workflows`, and `orchestrations`. It also adds the local regression suite `phase8-orchestration-regression` to guard the tool, policy, evidence, and approval behaviors that orchestration depends on.

## Future High-Level Architecture

Future phases are expected to add these bounded subsystems:

- Runtime: extends controlled local execution with additional bounded adapters.
- Gateway: mediates allowed tool calls and schema validation.
- Tracing: extends Phase 2 traces with model, tool, retrieval, policy, approval, and security spans.
- Policies: evaluates deterministic security and governance controls.
- Approvals: records explicit local human decisions and controlled single-use resume attempts.
- Security: runs prompt-injection and red-team scenarios.
- Benchmarks: stores regression suites and historical comparisons.
- Evidence: organizes artifacts supporting decisions.
- Release: extends local qualification records into optional deployment workflows.
- Reports: generates local summaries and decision records.

## Phase Boundaries

Phase 0 established the foundation:

- Typed configuration.
- Secure path validation.
- SQLite initialization.
- Audit-event foundation.
- Logging.
- CLI health checks.
- Architecture documentation.
- Tests.

Phase 1 established only the core deterministic harness:

- Strict task, result, run, evaluation, and summary models.
- Synchronous framework-independent adapter contract.
- Injected in-memory registry.
- Deterministic echo adapter.
- Explicit lifecycle state machine.
- Exact structural equality evaluator.
- SQLite persistence for tasks, runs, results, and evaluations.

Phase 2 adds only structured tracing:

- Strict trace, span, event, timeline, and summary models.
- Safe trace/span/event identifiers.
- Synchronous trace recorder and span context manager.
- SQLite schema version 3 trace tables and repository.
- CLI trace listing, timeline display, run lookup, and JSON export.
- Centralized trace sanitization.

Phase 3 adds only the controlled deterministic Tool Gateway:

- Strict tool contract models and enums.
- Static injected built-in registry.
- Gateway lifecycle with lookup, validation, safety, execution, evidence, persistence, and trace events.
- Three built-ins: calculator, safe file read, and local document search.
- Deterministic tool-agent integration through a narrow gateway interface.
- SQLite schema version 4 tool and evidence tables.
- CLI tool, tool-call, and evidence inspection commands.

Phase 4 adds only the deterministic Policy Engine:

- Strict policy-set, rule, matcher, condition, context, decision, analysis, and pending approval models.
- Versioned `configs/policies.yaml` loading with fail-closed behavior.
- Gateway integration after safety validation and before execution.
- Policy spans, trace events, audit events, and persisted policy decisions.
- CLI policy listing, validation, analysis, simulation, and policy-decision inspection.

Phase 5 adds only the Human Approval Gate:

- Strict approval request, decision, review, resume, execution, and summary models.
- Durable SQLite approval lifecycle persistence.
- Canonical SHA-256 request fingerprints.
- CLI list/show/approve/reject/cancel/resume/decision/execution/run commands.
- Gateway creation of approval requests for `REQUIRE_APPROVAL` decisions.
- Dedicated resume path that creates linked resumed runs, traces, and tool calls.
- Replay prevention, expiration, audit events, and approval trace events.

Phase 6 adds only evidence-based evaluation and regression:

- Strict versioned evaluation datasets and suites.
- Deterministic assertion registry and assertion result persistence.
- Read-only artifact collection from results, tools, evidence, policies, approvals, traces, and audit events.
- Explicit immutable baseline snapshots.
- Deterministic regression comparison and severity classification.
- Local JSON and Markdown reports.
- Evaluation, baseline, and regression CLI commands.

Phase 7 adds only release qualification and quality gating:

- Strict build candidate, release profile, qualification run, input, rule result, manifest, comparison, and trace models.
- Immutable build-candidate fingerprints over local policy, configuration, environment, version, schema, and source metadata.
- Local release profile loading and static profile analysis.
- Read-only qualification input collection from completed Phase 6 records and related governance artifacts.
- Typed deterministic qualification rules and conservative decision aggregation.
- Local JSON/Markdown release reports and integrity-checked manifests.
- Qualification comparison and degradation exit codes.
- Candidate, release profile, and release qualification CLI commands.

Phase 8 adds only controlled multi-agent orchestration:

- Strict versioned agent profile, workflow, orchestration run, task, attempt, message, event, and result models.
- Local profile and workflow loading from configured roots with content hashes and static analysis.
- Deterministic sequential scheduler over validated DAG dependencies.
- Bounded retries, task/message/tool/attempt budgets, cancellation, block, verify, and controlled resume.
- Agent communication only through persisted structured messages and bounded context rebuilding.
- Tool-backed tasks routed through existing RunManager, Tool Gateway, Policy Engine, approval, trace, evidence, and audit services.
- Orchestration CLI commands and a Phase 8 regression fixture.

Red-team scenarios, dashboards, Ollama integration, external APIs, network tools, shell tools, file writes by tools, file deletion, notifications, enterprise identity, deployment automation, LLM-as-judge scoring, distributed workers, dynamic workflows, recursive agents, and USMOS integration are reserved for later phases.

## Security Trust Boundaries

The project root is the primary filesystem trust boundary. Writable directories must resolve inside that root and must not use `..` traversal. The project root itself is not accepted as a writable application target.

Configuration is trusted only after Pydantic validation and path validation. SQLite is local state, not a remote service. Logs are local operational records, not a substitute for evidence-backed decisions. Trace exports are restricted to `reports/` or `sandbox/`.

JSON task files are treated as untrusted input. They must be project-local `.json` files, remain read-only, and pass strict model validation. Agent IDs are resolved only through the injected registry; task input cannot dynamically import or load an adapter.

Tool names and arguments in task input are also untrusted data. They can request only a registered built-in tool, and every request still passes through schema validation, gateway safety checks, persistence, and tracing before a result is returned.

## Deterministic Controls Around Probabilistic Agents

AI agents are probabilistic systems. They can produce useful results while still making invalid assumptions, unsafe tool calls, or unsupported claims. SentinelForge is designed so deterministic controls surround agent behavior: schemas, policies, approval gates, trace records, and evidence requirements must constrain what an agent can do and what decisions can be made from its outputs.

## Critical Violations Override Scores

Aggregate scores can hide severe failures. A release candidate with excellent average performance can still be unsafe if it contains a critical security violation. SentinelForge treats critical violations as non-overridable blockers because evidence quality, traceability, and safety constraints matter more than aggregate convenience.
