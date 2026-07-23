# ADR-005: Deterministic Policy Engine

## Status

Accepted

## Context

Phase 3 introduced a controlled Tool Gateway, but gateway safety checks are not enough to express governance decisions such as which agent may use a tool, which project-relative resources are allowed, what must be denied, and which requests need human approval later. SentinelForge needs deterministic authorization before tool execution without adding a premature approval workflow or unsafe dynamic policy language.

## Decision

Phase 4 introduces a synchronous deterministic Policy Engine evaluated after gateway safety validation and before built-in tool execution. The only final decisions are:

- `ALLOW`
- `DENY`
- `REQUIRE_APPROVAL`

`DENY` and `REQUIRE_APPROVAL` block execution before the tool implementation is called. `REQUIRE_APPROVAL` records a pending approval requirement snapshot only; it does not create approval queues, approve/reject commands, notifications, or UI.

Policies are loaded from the versioned project-local YAML file `configs/policies.yaml`. Missing, invalid, disabled, or failing policy configuration fails closed as a `DENY` decision with evaluation status `ERROR`.

Rules support deterministic subject matchers, resource matchers, and typed conditions. Empty subject or resource matchers match nothing unless `match_any: true` is explicit. Policy rules do not use regexes, globs, imports, subprocesses, dynamic loading, Python callbacks, executable expressions, network calls, or shell commands.

Conflict resolution is stable:

1. Highest numeric priority wins.
2. Equal priority uses `DENY > REQUIRE_APPROVAL > ALLOW`.
3. Same effect ties select the lexicographically first rule ID.

SQLite schema version 5 adds `policy_sets`, `policy_rules`, and `policy_decisions`. Policy decisions link to runs, traces, and tool calls through `policy_decisions.tool_call_id` rather than altering historical `tool_calls` rows. Policy evaluation adds trace spans/events and audit event types for allowed, denied, approval-required, and evaluation-error outcomes.

## Consequences

Every normal gateway-mediated tool call now requires an `ALLOW` policy decision after argument and safety validation. Existing tool outputs for allowed calls remain unchanged; blocked calls return a structured policy decision payload and no evidence records because the tool did not execute.

The CLI can validate, analyze, show, and simulate policies, and can inspect persisted policy decisions by decision ID, tool-call ID, or run ID. Policy-specific exit codes are added without changing previous codes `0` through `10`:

- `11`: policy denied.
- `12`: approval required.
- `13`: policy configuration or evaluation error.

## Security Implications

The policy engine makes authorization auditable and deterministic, but it is not a complete sandbox or human-approval system. It depends on the Tool Gateway safety layer for path resolution and non-negotiable execution invariants. Later phases still need a Human Approval Gate, stronger artifact provenance, red-team tests, release-governance rules, and user-facing review workflows.
