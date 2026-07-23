# ADR-009: Controlled Multi-Agent Orchestration Runtime

## Status

Accepted for Phase 8.

## Context

Phases 0 through 7 provide a local deterministic harness, structured traces, a controlled Tool Gateway, fail-closed policy decisions, a Human Approval Gate, evidence-backed evaluations, baselines, regressions, and release qualification. A single agent task can now be tested and governed, but larger work often needs multiple specialized roles such as planning, research, implementation, validation, review, and summarization.

SentinelForge needs multi-agent coordination without becoming an uncontrolled autonomous agent framework. Agents must not communicate arbitrarily, call tools directly, mutate orchestration state, resume approvals, create recursive agents, or change workflow topology at runtime. Existing Gateway, policy, approval, trace, evidence, audit, evaluation, and release controls must remain mandatory.

## Decision

SentinelForge adds SQLite schema version 9 for controlled orchestration state:

- agent profiles,
- workflow definitions,
- workflow tasks,
- workflow edges,
- orchestration runs,
- orchestration agent tasks,
- agent task attempts,
- agent messages,
- orchestration events,
- orchestration results.

Agent profiles are versioned local YAML or JSON resources under `configs/agents/`. They define role, lifecycle status, bounded instructions, allowed capabilities, allowed and denied tools, attempt/tool/context/output budgets, evidence expectations, and output validation requirements.

Workflow definitions are versioned local YAML or JSON resources under `configs/workflows/`. They declare a static DAG with an entry task, typed dependency edges, required output keys, task failure policies, retry/tool/message budgets, and content hashes. The loader validates path safety, schema strictness, DAG acyclicity, reachability, dangling edges, permission expansion, unavailable tools, profile limits, global limits, and content-hash integrity. The analyzer reports deterministic findings without executing agents.

The Phase 8 scheduler is deterministic and sequential. It selects the next ready task by topological level, declared order, and task ID. Parallel execution, dynamic task creation, recursive agents, remote workers, queues, daemons, and background schedulers are explicitly out of scope.

Agent-to-agent communication is persisted as structured messages with source, target, type, visibility, sequence number, evidence references, and content hash. Task context is rebuilt from bounded persisted request, workflow, dependency, and visible-message data. There is no shared mutable memory outside controlled state.

Agents may propose tool-backed work only through workflow task metadata handled by the local runtime. Tool-backed work is converted into a normal child `AgentTask` for the existing `deterministic-tool-agent` and executed through the RunManager. That path preserves Tool Gateway safety validation, deterministic policy evaluation, Human Approval Gate behavior, trace spans/events, evidence records, and audit logging. A `REQUIRE_APPROVAL` decision blocks the orchestration and stores the approval request ID on the waiting task; approval and resume remain explicit controlled operations.

Orchestration exposes explicit create, run, resume, cancel, inspect, and verify commands under `agent-profiles`, `workflows`, and `orchestrations`. New exit codes 45 through 59 are reserved for Phase 8 profile, workflow, orchestration, budget, state, task, output-validation, integrity, and internal failures. Existing exit codes 0 through 44 remain unchanged.

## Consequences

SentinelForge can now coordinate several specialized local roles on one bounded task while preserving deterministic control over workflow state, permissions, tools, approvals, messages, evidence, and termination.

The runtime is intentionally conservative. It is useful for local analysis/review/implementation/validation pipelines, but it does not provide autonomous planning, distributed execution, remote agents, background queues, plugin execution, browser automation, arbitrary subprocesses, dynamic Python execution, or LLM-based governance.

Tool-backed orchestration tasks can create child runs and evidence, so orchestration records reference existing run, trace, tool, policy, approval, evidence, and audit artifacts rather than duplicating those systems.

Blocked runs are resumable only through explicit state transitions and existing approval consumption. Terminal runs are not replayed. Verification recomputes immutable request/workflow hash linkage so stale workflow definitions or tampered run payloads fail closed.

Evaluation integration remains local: the `phase8-orchestration-regression` suite guards the governed tool, policy, evidence, and approval behaviors that orchestration depends on, while direct orchestration behavior is covered by unit and CLI integration tests.
